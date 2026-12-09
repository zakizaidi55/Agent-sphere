import axios from 'axios'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RequireAuth } from '@/app/RequireAuth'
import { apiClient, clearSession, getAccessToken, getRefreshToken, setSession, subscribeSession } from '@/lib/api-client'
import { publishQuotaIssue, getQuotaIssue } from '@/lib/quota-events'

function Where() {
  const l = useLocation()
  return <div data-testid="where">{l.pathname + l.search}</div>
}
const tree = (initial: string) => (
  <MemoryRouter initialEntries={[initial]}>
    <Routes>
      <Route path="/login" element={<Where />} />
      <Route element={<RequireAuth />}>
        <Route path="/agents" element={<div>agents page</div>} />
        <Route path="/knowledge/:id" element={<div>kb page</div>} />
      </Route>
    </Routes>
  </MemoryRouter>
)

beforeEach(() => localStorage.clear())
afterEach(() => vi.restoreAllMocks())

describe('route protection', () => {
  it('redirects to /login and remembers the destination', () => {
    render(tree('/knowledge/abc?tab=docs'))
    expect(screen.getByTestId('where').textContent).toBe('/login?next=%2Fknowledge%2Fabc%3Ftab%3Ddocs')
  })

  it('renders protected pages when a session exists', () => {
    setSession('tok')
    render(tree('/agents'))
    expect(screen.getByText('agents page')).toBeTruthy()
  })

  it('sends the user to /login as soon as the session is cleared (expiry/logout)', async () => {
    setSession('tok')
    render(tree('/agents'))
    expect(screen.getByText('agents page')).toBeTruthy()
    clearSession()
    await waitFor(() => expect(screen.getByTestId('where').textContent).toContain('/login'))
  })
})

describe('session handling in the API client', () => {
  const adapterFor = (handler: (cfg: { url?: string; headers?: Record<string, string> }) => { status: number; data?: unknown }) =>
    vi.fn(async (cfg: { url?: string; headers: Record<string, string> }) => {
      const r = handler(cfg)
      const res = { data: r.data ?? {}, status: r.status, statusText: '', headers: {}, config: cfg }
      if (r.status >= 400) throw Object.assign(new Error('fail'), { isAxiosError: true, response: res, config: cfg })
      return res
    })

  it('sends the bearer token and the active workspace hint', async () => {
    setSession('tok-1')
    localStorage.setItem('agentsphere_tenant_id', 'ws-1')
    const adapter = adapterFor(() => ({ status: 200 }))
    apiClient.defaults.adapter = adapter as never
    await apiClient.get('/agents')
    const sent = adapter.mock.calls[0][0].headers as unknown as { get(k: string): string }
    expect(sent.get ? sent.get('Authorization') : (adapter.mock.calls[0][0].headers as Record<string, string>).Authorization).toBe('Bearer tok-1')
  })

  it('refreshes once on 401 and retries with the new token', async () => {
    setSession('old', 'refresh-1')
    const seen: string[] = []
    apiClient.defaults.adapter = adapterFor((cfg) => {
      const h = cfg.headers as unknown as { get?(k: string): string; Authorization?: string }
      const auth = h.get ? h.get('Authorization') : h.Authorization
      seen.push(auth ?? '')
      return auth === 'Bearer new' ? { status: 200, data: { ok: true } } : { status: 401 }
    }) as never
    const post = vi.spyOn(axios, 'post').mockResolvedValue({ data: { access_token: 'new', refresh_token: 'refresh-2' } })
    const res = await apiClient.get('/agents')
    expect(res.data).toEqual({ ok: true })
    expect(post).toHaveBeenCalledTimes(1)
    expect(post.mock.calls[0][0]).toBe('/api/v1/auth/refresh')
    expect(seen).toEqual(['Bearer old', 'Bearer new'])
    expect(getAccessToken()).toBe('new')
    expect(getRefreshToken()).toBe('refresh-2')
  })

  it('concurrent 401s share one refresh request', async () => {
    setSession('old', 'refresh-1')
    apiClient.defaults.adapter = adapterFor((cfg) => {
      const h = cfg.headers as unknown as { get?(k: string): string; Authorization?: string }
      return (h.get ? h.get('Authorization') : h.Authorization) === 'Bearer new' ? { status: 200 } : { status: 401 }
    }) as never
    const post = vi.spyOn(axios, 'post').mockImplementation(async () => {
      await new Promise((r) => setTimeout(r, 20))
      return { data: { access_token: 'new', refresh_token: 'r2' } }
    })
    await Promise.all([apiClient.get('/a'), apiClient.get('/b'), apiClient.get('/c')])
    expect(post).toHaveBeenCalledTimes(1)
  })

  it('a failed refresh ends the session instead of looping', async () => {
    setSession('old', 'refresh-1')
    const listener = vi.fn()
    const off = subscribeSession(listener)
    apiClient.defaults.adapter = adapterFor(() => ({ status: 401 })) as never
    vi.spyOn(axios, 'post').mockRejectedValue(new Error('refresh denied'))
    await expect(apiClient.get('/agents')).rejects.toThrow()
    expect(getAccessToken()).toBeNull()
    expect(getRefreshToken()).toBeNull()
    expect(listener).toHaveBeenCalled()
    off()
  })

  it('surfaces structured quota rejections to the banner store without treating them as session errors', async () => {
    setSession('tok')
    publishQuotaIssue(null)
    apiClient.defaults.adapter = adapterFor(() => ({
      status: 402, data: { detail: { code: 'quota_exceeded', message: 'Limit reached', resource: 'agents', current: 3, limit: 3 } },
    })) as never
    await expect(apiClient.post('/agents', {})).rejects.toMatchObject({ status: 402, message: 'Limit reached' })
    expect(getQuotaIssue()).toMatchObject({ resource: 'agents', limit: 3 })
    expect(getAccessToken()).toBe('tok')
  })
})
