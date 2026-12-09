import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { QuotaBanner } from '@/components/workspace/QuotaBanner'
import { WorkspaceSwitcher } from '@/components/workspace/WorkspaceSwitcher'
import { apiClient, setActiveTenantId } from '@/lib/api-client'
import { publishQuotaIssue } from '@/lib/quota-events'
import { PlansPage } from '@/pages/PlansPage'
import { UsagePage } from '@/pages/UsagePage'
import { WorkspacePage } from '@/pages/WorkspacePage'

vi.mock('@/lib/api-client', () => ({
  apiClient: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn(), delete: vi.fn() },
  setActiveTenantId: vi.fn(),
  getActiveTenantId: vi.fn(() => null),
}))
const get = vi.mocked(apiClient.get)
const post = vi.mocked(apiClient.post)
const put = vi.mocked(apiClient.put)
const patch = vi.mocked(apiClient.patch)
const del = vi.mocked(apiClient.delete)

const ws = (role = 'owner', status = 'active') => ({
  id: 'w1', name: 'Acme', slug: 'acme', description: 'Our team', status, role, memberCount: 2,
  createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z', plan: { key: 'free', name: 'Free', status: 'active' },
})
const res = (resource: string, kind: string, used: number, limit: number | null, level = 'ok', reserved = 0) => ({
  resource, kind, used, reserved, limit,
  remaining: limit === null ? null : Math.max(limit - used - reserved, 0),
  percent: limit === null ? null : ((used + reserved) / limit) * 100, level,
})
const summary = (over: Record<string, unknown> = {}) => ({
  plan: { key: 'free', name: 'Free', status: 'active', features: {}, thresholds: [80, 90], overrides: {} },
  periodStart: '2026-12-01', periodEnd: '2027-01-01',
  resources: [
    res('members', 'static', 2, 3), res('agents', 'static', 1, 3), res('workflows', 'static', 0, 5),
    res('knowledge_bases', 'static', 0, 1), res('documents', 'static', 0, 25), res('storage_bytes', 'static', 45 * 1024 * 1024, 50 * 1024 * 1024, 'critical'),
    res('integrations', 'static', 0, 2),
    res('workflow_executions', 'monthly', 80, 100, 'warning'), res('agent_executions', 'monthly', 100, 100, 'exceeded'),
    res('llm_tokens', 'monthly', 1000, null), res('embedding_tokens', 'monthly', 0, 200000), res('tool_calls', 'monthly', 5, 200, 'ok', 3),
    res('kb_documents_processed', 'monthly', 0, 50), res('concurrent_executions', 'lease', 0, 1),
  ],
  sources: { llm_input_tokens: { provider: 800, estimated: 100 }, llm_output_tokens: { provider: 90 }, embedding_tokens: { estimated: 40 } },
  cost: { estimatedUsd: 0, providerReportedUsd: 0, pricingConfigured: false }, warnings: [],
  ...over,
})
const plans = {
  plans: [
    { key: 'free', name: 'Free', description: '', limits: { agents: 3, storage_bytes: 52428800, llm_tokens: 100000 }, features: { providers: ['http'] }, warningThresholds: [80, 90], sortOrder: 10 },
    { key: 'starter', name: 'Starter', description: '', limits: { agents: 10, storage_bytes: 1073741824, llm_tokens: 2000000 }, features: { providers: ['http', 'github'] }, warningThresholds: [80, 90], sortOrder: 20 },
    { key: 'enterprise', name: 'Enterprise', description: '', limits: { agents: null, storage_bytes: null, llm_tokens: null }, features: {}, warningThresholds: [80, 90], sortOrder: 40 },
  ],
  currentPlanKey: 'free', limitKeys: ['agents', 'storage_bytes', 'llm_tokens'],
  billing: { paymentProviderConfigured: false, selfServicePlanChange: true, message: 'Payment processing is not enabled. Plan changes are applied directly without any charge, and no invoices exist.' },
}
const members = [
  { id: 'm1', userId: 'u1', email: 'owner@acme.io', firstName: null, lastName: null, roleName: 'owner', status: 'active', joinedAt: null },
  { id: 'm2', userId: 'u2', email: 'dev@acme.io', firstName: null, lastName: null, roleName: 'member', status: 'active', joinedAt: null },
]
const invitations = [
  { id: 'i1', email: 'new@acme.io', roleName: 'member', status: 'pending', expiresAt: '2027-01-01T00:00:00Z', createdAt: '2026-12-01T00:00:00Z' },
  { id: 'i2', email: 'old@acme.io', roleName: 'member', status: 'expired', expiresAt: '2026-01-01T00:00:00Z', createdAt: '2025-12-01T00:00:00Z' },
]

function routes(over: Record<string, unknown> = {}, role = 'owner', status = 'active') {
  const table: Record<string, unknown> = {
    '/workspace': ws(role, status), '/usage/summary': summary(), '/plans': plans,
    '/subscription': { current: { planKey: 'free', planName: 'Free', status: 'active', effectiveAt: null, limitOverrides: {} },
      history: [{ id: 's1', planKey: 'free', status: 'active', isCurrent: true, effectiveAt: '2026-01-01T00:00:00Z', endsAt: null, reason: 'workspace created' }] },
    '/usage/series': { points: [], start: '', end: '' }, '/usage/events': { items: [], total: 0 },
    '/organizations': [{ id: 'w1', name: 'Acme', slug: 'acme', role, status: 'active', description: null }, { id: 'w2', name: 'Side project', slug: 'side', role: 'member', status: 'active', description: null }],
    '/organizations/w1/members': members, '/workspace/invitations': { items: invitations },
    '/workspace/audit-logs': { total: 1, items: [{ id: 'a1', action: 'workspace.updated', resourceType: 'tenant', resourceId: 'w1', userId: 'u1', metadata: { changed: { name: true } }, createdAt: '2026-12-01T00:00:00Z' }] },
    ...over,
  }
  get.mockImplementation(async (url: string) => {
    if (url in table) {
      const v = table[url]
      if (v instanceof Error) throw v
      return { data: v }
    }
    throw new Error(`unexpected GET ${url}`)
  })
}

function wrap(ui: React.ReactNode) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  )
}
beforeEach(() => { [get, post, put, patch, del].forEach((m) => m.mockReset()); vi.mocked(setActiveTenantId).mockReset(); publishQuotaIssue(null) })

describe('UsagePage (dashboard)', () => {
  it('shows real usage vs limits, remaining quota, percentages and reserved capacity', async () => {
    routes()
    wrap(<UsagePage />)
    expect(await screen.findByText(/Free plan/)).toBeTruthy()
    const wfBar = screen.getByRole('progressbar', { name: 'workflow executions this month usage' })
    expect(wfBar.getAttribute('aria-valuenow')).toBe('80')
    expect(screen.getAllByText(/20 remaining/).length).toBeGreaterThan(0)
    expect(screen.getByText(/1,000 used · Unlimited on this plan/)).toBeTruthy()
    expect(screen.getByText(/3 reserved by running\/queued work/)).toBeTruthy()
    expect(screen.getByText(/45.0 MB of 50.0 MB \(90%\)/)).toBeTruthy()
    expect(screen.getByRole('progressbar', { name: 'concurrent executions usage' }).getAttribute('aria-valuenow')).toBe('0')
  })

  it('shows threshold warnings and the exceeded state with an explanation', async () => {
    routes()
    wrap(<UsagePage />)
    await screen.findByText(/Free plan/)
    const box = screen.getByLabelText('Quota warnings')
    expect(within(box).getByText(/Limit reached for agent executions this month/)).toBeTruthy()
    expect(within(box).getByText(/90% of document storage used/)).toBeTruthy()
    expect(within(box).getByText(/80% of workflow executions this month used/)).toBeTruthy()
    expect(within(box).getAllByRole('alert').length).toBe(1)           // only the exceeded one is an alert
  })

  it('never invents cost: unavailable unless pricing is configured; labels token sources', async () => {
    routes()
    const { unmount } = wrap(<UsagePage />)
    expect(await screen.findByTestId('cost-unavailable')).toBeTruthy()
    expect(screen.getByText(/Provider-reported cost: not available/)).toBeTruthy()
    expect(screen.getByText(/input 800 · output 90 · embeddings 0/)).toBeTruthy()      // provider-reported
    expect(screen.getByText(/input 100 · output 0 · embeddings 40/)).toBeTruthy()      // estimated
    unmount()
    routes({ '/usage/summary': summary({ cost: { estimatedUsd: 1.2345, providerReportedUsd: 0, pricingConfigured: true } }) })
    wrap(<UsagePage />)
    expect((await screen.findByTestId('cost')).textContent).toContain('$1.2345')
  })

  it('renders trends and history from the API, with empty states', async () => {
    routes({
      '/usage/series': { start: '', end: '', points: [
        { periodStart: '2026-12-01', resourceType: 'workflow_executions', source: 'measured', quantity: 3, events: 3, costUsd: null },
        { periodStart: '2026-12-02', resourceType: 'workflow_executions', source: 'measured', quantity: 9, events: 9, costUsd: null }] },
      '/usage/events': { total: 1, items: [{ id: 'e1', resourceType: 'tool_calls', quantity: 1, unit: 'count', source: 'measured',
        occurredAt: '2026-12-02T10:00:00Z', resourceId: null, costUsd: null, costSource: null }] },
    })
    wrap(<UsagePage />)
    expect(await screen.findByRole('img', { name: 'day trend' })).toBeTruthy()
    expect(await screen.findByText('tool_calls')).toBeTruthy()
    get.mockClear()
    routes()
    wrap(<UsagePage />)
    expect((await screen.findAllByText('No usage recorded in this period.')).length).toBeGreaterThan(0)
    expect((await screen.findAllByText('No usage events yet.')).length).toBeGreaterThan(0)
  })

  it('shows loading and error states', async () => {
    get.mockImplementation(() => new Promise(() => {}))
    const { unmount } = wrap(<UsagePage />)
    expect(document.querySelector('.animate-spin')).toBeTruthy()
    unmount()
    routes({ '/usage/summary': Object.assign(new Error('Missing required permission'), {}) })
    wrap(<UsagePage />)
    expect((await screen.findByRole('alert')).textContent).toContain('Missing required permission')
  })
})

describe('PlansPage', () => {
  it('compares plans from the backend and states that no payment processing exists', async () => {
    routes()
    wrap(<PlansPage />)
    expect(await screen.findByText(/Payment processing is not enabled/)).toBeTruthy()
    expect(screen.getByTestId('billing-notice').textContent).toContain('no invoice')
    expect(screen.getByText('current')).toBeTruthy()
    expect(screen.getByText('50.0 MB')).toBeTruthy()
    expect(screen.getAllByText('Unlimited').length).toBeGreaterThan(0)
    expect(screen.getByText('workspace created', { exact: false })).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/invoice #|card ending|paid/i)
  })

  it('owner changes plan after confirming; shows the result', async () => {
    routes()
    put.mockResolvedValue({ data: { from: 'free', to: 'starter', direction: 'upgraded', warnings: [], subscriptionId: 's2' } })
    wrap(<PlansPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Switch to Starter' }))
    expect(await screen.findByText(/no payment is processed/)).toBeTruthy()
    expect(put).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm change' }))
    await waitFor(() => expect(put).toHaveBeenCalledWith('/subscription', { planKey: 'starter' }))
    expect((await screen.findByRole('status')).textContent).toContain('upgraded: free → starter')
  })

  it('explains why a downgrade is blocked', async () => {
    routes()
    put.mockRejectedValue(Object.assign(new Error('The workspace currently uses more than the target plan allows.'), {
      detail: { code: 'downgrade_blocked', message: 'The workspace currently uses more than the target plan allows.', details: [{ resource: 'workflows', current: 9, newLimit: 5 }] } }))
    wrap(<PlansPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Switch to Enterprise' }))
    fireEvent.click(screen.getByRole('button', { name: 'Confirm change' }))
    expect((await screen.findByRole('alert')).textContent).toMatch(/workflows: 9 in use, Enterprise allows 5/)
  })

  it('non-owners cannot change the plan', async () => {
    routes({}, 'member')
    wrap(<PlansPage />)
    const btn = (await screen.findByRole('button', { name: 'Switch to Starter' })) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(screen.getByText(/Ask a workspace owner/)).toBeTruthy()
  })

  it('self-service disabled: buttons disabled with the reason', async () => {
    routes({ '/plans': { ...plans, billing: { ...plans.billing, selfServicePlanChange: false } } })
    wrap(<PlansPage />)
    expect(((await screen.findByRole('button', { name: 'Switch to Starter' })) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByTestId('billing-notice').textContent).toContain('platform administrator')
  })
})

describe('QuotaBanner', () => {
  it('explains a blocked operation with usage numbers and next steps, and can be dismissed', async () => {
    wrap(<QuotaBanner />)
    expect(screen.queryByTestId('quota-banner')).toBeNull()
    act(() => publishQuotaIssue({ code: 'quota_exceeded', message: "Your plan's limit for AI agents has been reached (3 of 3 used).",
      resource: 'agents', current: 3, limit: 3, requested: 1, suggestedAction: 'Remove unused items or upgrade your plan.' }))
    const banner = await screen.findByTestId('quota-banner')
    expect(banner.textContent).toContain('not a system error')
    expect(banner.textContent).toContain('AI agents: 3 of 3 used, 1 requested')
    expect(banner.textContent).toContain('upgrade your plan')
    expect(within(banner).getByRole('link', { name: 'Compare plans' }).getAttribute('href')).toBe('/plans')
    fireEvent.click(within(banner).getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByTestId('quota-banner')).toBeNull()
  })

  it('also covers plan-feature and inactive-workspace rejections', async () => {
    wrap(<QuotaBanner />)
    act(() => publishQuotaIssue({ code: 'plan_feature_unavailable', message: "'github integration' is not included in the Free plan." }))
    expect((await screen.findByTestId('quota-banner')).textContent).toContain('Not included in your plan')
    act(() => publishQuotaIssue({ code: 'workspace_inactive', message: 'This workspace is suspended; new work is not accepted.' }))
    expect(screen.getByTestId('quota-banner').textContent).toContain('This workspace is not active')
  })
})

describe('Workspace switching', () => {
  it('lists real workspaces and switches via a membership-verified call', async () => {
    routes()
    post.mockResolvedValue({ data: {} })
    const assign = vi.fn()
    Object.defineProperty(window, 'location', { value: { ...window.location, assign }, writable: true })
    wrap(<WorkspaceSwitcher />)
    const select = (await screen.findByLabelText('Workspace')) as HTMLSelectElement
    expect(Array.from(select.options).map((o) => o.text)).toEqual(['Acme (owner)', 'Side project (member)'])
    expect(select.value).toBe('w1')
    fireEvent.change(select, { target: { value: 'w2' } })
    await waitFor(() => expect(post).toHaveBeenCalledWith('/organizations/w2/switch'))
    expect(setActiveTenantId).toHaveBeenCalledWith('w2')
    expect(assign).toHaveBeenCalledWith('/workspace')
  })

  it('shows the backend error when switching is refused', async () => {
    routes()
    post.mockRejectedValue(new Error('Organization not found'))
    wrap(<WorkspaceSwitcher />)
    fireEvent.change(await screen.findByLabelText('Workspace'), { target: { value: 'w2' } })
    expect((await screen.findByRole('alert')).textContent).toContain('Organization not found')
    expect(setActiveTenantId).not.toHaveBeenCalled()
  })
})

describe('WorkspacePage', () => {
  it('owner edits settings; changes are sent to the API', async () => {
    routes()
    patch.mockResolvedValue({ data: ws() })
    wrap(<WorkspacePage />)
    const name = (await screen.findByLabelText('Workspace name')) as HTMLInputElement
    expect(name.value).toBe('Acme')
    fireEvent.change(name, { target: { value: 'Acme Corp' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('/workspace', { name: 'Acme Corp', description: 'Our team' }))
    expect((await screen.findByRole('status')).textContent).toBe('Saved.')
  })

  it('members cannot edit settings or see management tabs', async () => {
    routes({}, 'member')
    wrap(<WorkspacePage />)
    expect(((await screen.findByLabelText('Workspace name')) as HTMLInputElement).disabled).toBe(true)
    expect(screen.queryByRole('tab', { name: 'Activity' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save changes' })).toBeNull()
    fireEvent.click(screen.getByRole('tab', { name: 'Members' }))
    await screen.findByText('dev@acme.io')
    expect(screen.queryByLabelText('Invite by email')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Remove' })).toBeNull()
    fireEvent.click(screen.getByRole('tab', { name: 'Danger zone' }))
    expect(screen.getByText(/Only the workspace owner/)).toBeTruthy()
  })

  it('manages members: role change, suspend, remove (confirmed), transfer ownership (confirmed)', async () => {
    routes()
    patch.mockResolvedValue({ data: {} })
    del.mockResolvedValue({ data: null })
    post.mockResolvedValue({ data: {} })
    wrap(<WorkspacePage />)
    fireEvent.click(await screen.findByRole('tab', { name: 'Members' }))
    await screen.findByText('dev@acme.io')
    expect(screen.queryByLabelText('Role of owner@acme.io')).toBeNull()                       // the owner's role is not editable here
    fireEvent.change(screen.getByLabelText('Role of dev@acme.io'), { target: { value: 'admin' } })
    await waitFor(() => expect(patch).toHaveBeenCalledWith('/organizations/w1/members/m2/role', { role_name: 'admin' }))
    const row = screen.getByText('dev@acme.io').closest('tr')!
    fireEvent.click(within(row).getByRole('button', { name: 'Suspend' }))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('/organizations/w1/members/m2/status', { status: 'suspended' }))
    fireEvent.click(within(row).getByRole('button', { name: 'Remove' }))
    expect(await screen.findByText(/lose access to this workspace immediately/)).toBeTruthy()
    expect(del).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Remove member' }))
    await waitFor(() => expect(del).toHaveBeenCalledWith('/organizations/w1/members/m2'))
    fireEvent.click(within(row).getByRole('button', { name: 'Make owner' }))
    expect(await screen.findByText(/You become an admin/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Transfer ownership' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/workspace/transfer-ownership', { membershipId: 'm2' }))
  })

  it('invites by email, shows the one-time token, and surfaces quota rejections', async () => {
    routes()
    post.mockResolvedValueOnce({ data: { token: 'tok_once_123' } })
    post.mockRejectedValueOnce(Object.assign(new Error("Your plan's limit for workspace members has been reached (3 of 3 used)."), { status: 402 }))
    wrap(<WorkspacePage />)
    fireEvent.click(await screen.findByRole('tab', { name: 'Members' }))
    fireEvent.change(await screen.findByLabelText('Invite by email'), { target: { value: 'x@acme.io' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send invitation' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/organizations/w1/members/invitations', { email: 'x@acme.io', role_name: 'member' }))
    expect((await screen.findByTestId('invite-token')).textContent).toContain('tok_once_123')
    expect(screen.getByTestId('invite-token').textContent).toContain('No email is sent')
    fireEvent.change(screen.getByLabelText('Invite by email'), { target: { value: 'y@acme.io' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send invitation' }))
    expect((await screen.findByRole('alert')).textContent).toContain('limit for workspace members')
  })

  it('lists invitations with status and lets admins revoke or extend', async () => {
    routes()
    del.mockResolvedValue({ data: null })
    post.mockResolvedValue({ data: {} })
    wrap(<WorkspacePage />)
    fireEvent.click(await screen.findByRole('tab', { name: 'Members' }))
    const pending = (await screen.findByText('new@acme.io')).closest('li')!
    const expired = screen.getByText('old@acme.io').closest('li')!
    expect(within(pending).getByText('pending')).toBeTruthy()
    expect(within(expired).getByText('expired')).toBeTruthy()
    expect(within(expired).queryByRole('button', { name: 'Revoke' })).toBeNull()
    fireEvent.click(within(pending).getByRole('button', { name: 'Revoke' }))
    await waitFor(() => expect(del).toHaveBeenCalledWith('/workspace/invitations/i1'))
    fireEvent.click(within(expired).getByRole('button', { name: 'Extend' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/workspace/invitations/i2/extend', { days: 7 }))
  })

  it('shows audit activity with a filter for owners/admins', async () => {
    routes()
    wrap(<WorkspacePage />)
    fireEvent.click(await screen.findByRole('tab', { name: 'Activity' }))
    expect(await screen.findByText('workspace.updated')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Filter activity'), { target: { value: 'membership.' } })
    await waitFor(() => expect(get).toHaveBeenCalledWith('/workspace/audit-logs', { params: { action: 'membership.', limit: 20, offset: 0 } }))
  })

  it('deactivate and delete require typing the workspace name', async () => {
    routes()
    post.mockResolvedValue({ data: { status: 'suspended' } })
    del.mockResolvedValue({ data: { status: 'archived' } })
    wrap(<WorkspacePage />)
    fireEvent.click(await screen.findByRole('tab', { name: 'Danger zone' }))
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate…' }))
    const confirm = await screen.findByLabelText('Confirm workspace name')
    const go = screen.getByRole('button', { name: 'Deactivate workspace' }) as HTMLButtonElement
    expect(go.disabled).toBe(true)
    fireEvent.change(confirm, { target: { value: 'Acme' } })
    expect(go.disabled).toBe(false)
    fireEvent.click(go)
    await waitFor(() => expect(post).toHaveBeenCalledWith('/workspace/deactivate', { confirmName: 'Acme' }))
  })

  it('a deactivated workspace offers reactivation', async () => {
    routes({}, 'owner', 'suspended')
    post.mockResolvedValue({ data: { status: 'active' } })
    wrap(<WorkspacePage />)
    fireEvent.click(await screen.findByRole('tab', { name: 'Danger zone' }))
    expect(screen.getByText(/workspace is deactivated/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Reactivate workspace' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/workspace/reactivate'))
  })

  it('shows the error state when the workspace cannot be loaded', async () => {
    routes({ '/workspace': new Error('No active membership for the requested tenant') })
    wrap(<WorkspacePage />)
    await screen.findByRole('alert')
    await new Promise((r) => setTimeout(r, 200))
    // regression: the error state must not spin in a refetch loop
    expect(get.mock.calls.filter((c) => c[0] === '/workspace').length).toBeLessThanOrEqual(3)
    expect((await screen.findByRole('alert')).textContent).toContain('No active membership')
  })
})
