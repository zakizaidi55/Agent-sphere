import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AppShell } from '@/components/shell/AppShell'

const perms = vi.hoisted(() => ({ value: new Set<string>(), loading: false, workspace: undefined as unknown }))
const logout = vi.hoisted(() => vi.fn())

vi.mock('@/app/usePermissions', () => ({
  usePermissions: () => ({ can: (p: string) => perms.value.has(p), isLoading: perms.loading, error: null, workspace: perms.workspace }),
}))
vi.mock('@/features/approvals/NotificationBell', () => ({ NotificationBell: () => <button aria-label="Notifications">bell</button> }))
vi.mock('@/features/workspace/api', () => ({
  useOrganizations: () => ({ data: [{ id: 'w1', name: 'Acme', role: 'owner' }, { id: 'w2', name: 'Side', role: 'member' }] }),
  switchWorkspace: vi.fn(),
  apiErrorMessage: (e: Error) => e.message,
}))
vi.mock('@/lib/api-client', () => ({ logout: (...a: unknown[]) => logout(...a), getActiveTenantId: () => null, hasSession: () => true, subscribeSession: () => () => {} }))

const ALL = ['workspace:read', 'agent:read', 'workflow:read', 'workflow:create', 'trigger:read', 'approval:read', 'knowledge:read',
  'integration:read', 'tool:read', 'usage:read', 'audit:read']
const ws = (status = 'active', role = 'owner') => ({
  id: 'w1', name: 'Acme', status, role, plan: { key: 'free', name: 'Free', status: 'active' }, permissions: ALL,
  user: { id: 'u1', email: 'owner@acme.io', name: 'Olive Owner' },
})

function renderAt(path: string) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route element={<AppShell />}>
            <Route path="/dashboard" element={<div>dashboard page</div>} />
            <Route path="/agents/:id" element={<div>agent page</div>} />
            <Route path="/login" element={<div>login page</div>} />
            <Route path="/agents" element={<div>agents page</div>} />
          </Route>
          <Route path="/login" element={<div>login page</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
beforeEach(() => { perms.value = new Set(ALL); perms.loading = false; perms.workspace = ws(); logout.mockReset() })

describe('AppShell', () => {
  it('renders the grouped navigation with the active entry marked', () => {
    renderAt('/agents')
    const nav = screen.getAllByRole('navigation', { name: 'Main' })[0]
    for (const t of ['Overview', 'AI Workforce', 'Automation', 'Knowledge & Tools', 'Workspace']) expect(within(nav).getByText(t)).toBeTruthy()
    expect(within(nav).getByRole('link', { name: 'Agents' }).getAttribute('aria-current')).toBe('page')
    expect(within(nav).getByRole('link', { name: 'Workflows' }).getAttribute('aria-current')).toBeNull()
    expect(within(nav).getByRole('link', { name: 'Audit Logs' }).getAttribute('href')).toBe('/audit-logs')
    expect(screen.getByText('agents page')).toBeTruthy()
  })

  it('hides navigation the role cannot use', () => {
    perms.value = new Set(['workspace:read', 'agent:read'])
    renderAt('/agents')
    const nav = screen.getAllByRole('navigation', { name: 'Main' })[0]
    expect(within(nav).getByRole('link', { name: 'Agents' })).toBeTruthy()
    for (const hidden of ['Workflows', 'Approvals', 'Usage & Billing', 'Audit Logs', 'Knowledge Bases']) {
      expect(within(nav).queryByRole('link', { name: hidden })).toBeNull()
    }
  })

  it('shows skeletons while permissions load, not an empty or full menu', () => {
    perms.loading = true
    perms.workspace = undefined
    renderAt('/dashboard')
    expect(screen.getAllByLabelText('Loading navigation').length).toBeGreaterThan(0)
    expect(screen.queryByRole('link', { name: 'Agents' })).toBeNull()
  })

  it('has breadcrumbs, a workspace switcher, notifications and a skip link', () => {
    renderAt('/agents/0a1b2c3d-1111-2222-3333-444455556666')
    const crumbs = screen.getByRole('navigation', { name: 'Breadcrumb' })
    expect(within(crumbs).getByRole('link', { name: 'Agents' }).getAttribute('href')).toBe('/agents')
    expect(within(crumbs).getByText('Details').getAttribute('aria-current')).toBe('page')
    expect(screen.getByLabelText('Workspace')).toBeTruthy()
    expect(screen.getByLabelText('Notifications')).toBeTruthy()
    expect(screen.getByText('Skip to content').getAttribute('href')).toBe('#main')
  })

  it('mobile menu opens as a dialog with navigation and closes after choosing a page', async () => {
    renderAt('/dashboard')
    expect(screen.queryByRole('dialog')).toBeNull()
    fireEvent.click(screen.getByLabelText('Open menu'))
    const dialog = screen.getByRole('dialog', { name: 'Navigation menu' })
    fireEvent.click(within(dialog).getByRole('link', { name: 'Agents' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(screen.getByText('agents page')).toBeTruthy()
    fireEvent.click(screen.getByLabelText('Open menu'))
    fireEvent.click(screen.getByLabelText('Close menu'))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('profile menu shows the user and signs out to the login page', async () => {
    renderAt('/dashboard')
    fireEvent.click(screen.getByLabelText('Account menu'))
    expect(screen.getByText('owner@acme.io')).toBeTruthy()
    expect(screen.getByText('Acme · owner')).toBeTruthy()
    logout.mockResolvedValue(undefined)
    fireEvent.click(screen.getByRole('menuitem', { name: /Sign out/ }))
    await waitFor(() => expect(logout).toHaveBeenCalled())
    expect(await screen.findByText('login page')).toBeTruthy()
  })

  it('warns when the workspace is not active', () => {
    perms.workspace = ws('suspended')
    renderAt('/dashboard')
    expect(screen.getByRole('alert').textContent).toContain('suspended')
  })
})
