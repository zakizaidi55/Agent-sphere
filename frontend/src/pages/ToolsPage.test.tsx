import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ToolsPage } from '@/pages/ToolsPage'
import { apiClient } from '@/lib/api-client'

vi.mock('@/lib/api-client', () => ({
  apiClient: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
}))

const get = vi.mocked(apiClient.get)
const post = vi.mocked(apiClient.post)

const catalog = {
  categories: ['github', 'slack'],
  tools: [
    {
      key: 'github.list_repos', name: 'List repositories', description: 'List repos', category: 'github',
      version: '1.0.0', provider: 'github', risk: 'read', inputSchema: { type: 'object' },
      outputSchema: null, settingsSchema: {}, requiredPermissions: [], timeoutSeconds: 20,
      retry: { maxAttempts: 2, backoffSeconds: 0.5 },
      availability: { status: 'requires_connection', reason: null }, docs: 'Uses the GitHub API',
    },
    {
      key: 'slack.post_message', name: 'Send Slack message', description: 'Post', category: 'slack',
      version: '1.0.0', provider: 'slack', risk: 'write', inputSchema: { type: 'object' },
      outputSchema: null, settingsSchema: {}, requiredPermissions: [], timeoutSeconds: 20,
      retry: { maxAttempts: 1, backoffSeconds: 0.5 },
      availability: { status: 'requires_connection', reason: null }, docs: '',
    },
  ],
}
const providers = [
  {
    provider: 'github', label: 'GitHub', configFields: [],
    authTypes: [
      { authType: 'api_key', fields: ['token'], secretFields: ['token'] },
      { authType: 'oauth', fields: ['token'], secretFields: ['token'] },
    ],
    oauth: { supported: true, configured: false },
  },
]
const connection = {
  id: 'c1', provider: 'github', providerLabel: 'GitHub', name: 'Eng GitHub', authType: 'api_key',
  scope: 'tenant', ownerUserId: null, status: 'active', secretHint: '…9999', config: {}, scopes: [],
  expiresAt: null, lastCheckedAt: null, lastCheckOk: null, lastCheckMessage: null, rotatedAt: null,
  revokedAt: null, createdAt: '2026-01-01T00:00:00Z',
}

function routes(connections: unknown[] = [connection], executions: unknown[] = []) {
  get.mockImplementation(async (url: string) => {
    if (url === '/tools') return { data: catalog }
    if (url === '/integrations/providers') return { data: { providers } }
    if (url === '/integrations') return { data: { items: connections } }
    if (url === '/tool-executions') return { data: { items: executions, total: executions.length } }
    throw new Error(`unexpected GET ${url}`)
  })
}

function renderPage() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ToolsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('ToolsPage', () => {
  beforeEach(() => {
    get.mockReset()
    post.mockReset()
  })

  it('shows the real tool catalog with risk and availability, and opens details', async () => {
    routes()
    renderPage()
    expect(await screen.findByText('List repositories')).toBeTruthy()
    expect(screen.getAllByText('Needs a connection').length).toBe(2)
    fireEvent.click(screen.getAllByRole('button', { name: 'Details' })[0])
    expect(await screen.findByText('Uses the GitHub API')).toBeTruthy()
    expect(screen.getByText(/Input schema/i)).toBeTruthy()
  })

  it('lists connections without ever showing secrets', async () => {
    routes()
    renderPage()
    fireEvent.click(screen.getByRole('tab', { name: 'Connections' }))
    expect(await screen.findByText('Eng GitHub')).toBeTruthy()
    expect(screen.getByText(/secret …9999/)).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/ghp_/)
  })

  it('shows an empty state when nothing is connected', async () => {
    routes([])
    renderPage()
    fireEvent.click(screen.getByRole('tab', { name: 'Connections' }))
    expect(await screen.findByText(/No integrations connected yet/)).toBeTruthy()
  })

  it('connect form masks secret fields and posts the credentials', async () => {
    routes([])
    post.mockResolvedValue({ data: connection })
    renderPage()
    fireEvent.click(screen.getByRole('tab', { name: 'Connections' }))
    await screen.findByText(/No integrations connected yet/)
    fireEvent.click(screen.getByRole('button', { name: /Connect integration/ }))
    fireEvent.change(await screen.findByLabelText('Provider'), { target: { value: 'github' } })
    fireEvent.change(await screen.findByLabelText('Connection name'), { target: { value: 'My GH' } })
    const token = screen.getByLabelText('Token') as HTMLInputElement
    expect(token.type).toBe('password')
    fireEvent.change(token, { target: { value: 'ghp_secret' } })
    fireEvent.click(screen.getByRole('button', { name: 'Connect' }))
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/integrations', {
        provider: 'github', name: 'My GH', authType: 'api_key',
        credentials: { token: 'ghp_secret' }, config: {}, scope: 'tenant',
      }),
    )
  })

  it('explains when OAuth is not configured on the server', async () => {
    routes([])
    renderPage()
    fireEvent.click(screen.getByRole('tab', { name: 'Connections' }))
    await screen.findByText(/No integrations connected yet/)
    fireEvent.click(screen.getByRole('button', { name: /Connect integration/ }))
    fireEvent.change(await screen.findByLabelText('Provider'), { target: { value: 'github' } })
    fireEvent.change(await screen.findByLabelText('Authentication'), { target: { value: 'oauth' } })
    expect(await screen.findByTestId('oauth-not-configured')).toBeTruthy()
  })

  it('surfaces backend errors when connecting fails', async () => {
    routes([])
    post.mockRejectedValue({ response: { data: { detail: 'A connection with this name already exists' } } })
    renderPage()
    fireEvent.click(screen.getByRole('tab', { name: 'Connections' }))
    await screen.findByText(/No integrations connected yet/)
    fireEvent.click(screen.getByRole('button', { name: /Connect integration/ }))
    fireEvent.change(await screen.findByLabelText('Provider'), { target: { value: 'github' } })
    fireEvent.change(await screen.findByLabelText('Connection name'), { target: { value: 'dup' } })
    fireEvent.change(screen.getByLabelText('Token'), { target: { value: 'x' } })
    fireEvent.click(screen.getByRole('button', { name: 'Connect' }))
    expect((await screen.findByRole('alert')).textContent).toContain('already exists')
  })

  it('shows tool execution history from the backend', async () => {
    routes([connection], [
      {
        id: 't1', toolKey: 'github.list_repos', toolVersion: '1.0.0', status: 'failed', attempts: 2,
        durationMs: 120, errorCode: 'auth_failed', error: 'GitHub: authentication failed',
        inputMeta: {}, outputMeta: {}, workflowExecutionId: 'w1', approvalId: null,
        startedAt: '2026-01-01T00:00:00Z', createdAt: '2026-01-01T00:00:00Z',
      },
    ])
    renderPage()
    fireEvent.click(screen.getByRole('tab', { name: 'Execution history' }))
    const row = (await screen.findByText('github.list_repos')).closest('tr')!
    expect(within(row).getByText('failed')).toBeTruthy()
    expect(within(row).getByText(/auth_failed/)).toBeTruthy()
    expect(within(row).getByText('120 ms')).toBeTruthy()
  })

  it('disconnect asks for confirmation then calls the API', async () => {
    routes()
    vi.mocked(apiClient.delete).mockResolvedValue({ data: null })
    renderPage()
    fireEvent.click(screen.getByRole('tab', { name: 'Connections' }))
    await screen.findByText('Eng GitHub')
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }))
    expect(await screen.findByText(/stored credential is destroyed/)).toBeTruthy()
    fireEvent.click(screen.getAllByRole('button', { name: 'Disconnect' }).at(-1)!)
    await waitFor(() => expect(apiClient.delete).toHaveBeenCalledWith('/integrations/c1'))
  })
})
