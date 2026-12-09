import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DashboardPage } from '@/pages/DashboardPage'

const h = vi.hoisted(() => ({
  perms: new Set<string>(),
  overview: vi.fn(),
  state: {} as Record<string, { data?: unknown; isLoading?: boolean; error?: unknown }>,
}))

vi.mock('@/app/usePermissions', () => ({
  usePermissions: () => ({ can: (p: string) => h.perms.has(p), isLoading: false, error: null,
    workspace: { id: 'w1', name: 'Acme', plan: { key: 'free', name: 'Free', status: 'active' } } }),
}))
const q = (k: string) => ({ isLoading: false, error: null, ...(h.state[k] ?? {}) })
vi.mock('@/features/agents/api', () => ({ useAgents: () => q('agents') }))
vi.mock('@/features/approvals/api', () => ({ useApprovals: () => q('approvals') }))
vi.mock('@/features/automation/api', () => ({ useTriggers: () => q('triggers') }))
vi.mock('@/features/knowledge/api', () => ({ useKnowledgeBases: () => q('kbs') }))
vi.mock('@/features/workflows/api', () => ({
  useWorkflows: () => q('workflows'),
  useExecutionOverview: (p: unknown) => { h.overview(p); return q('overview') },
}))
vi.mock('@/features/workspace/api', () => ({
  useUsageSummary: () => q('usage'),
  useAuditLogs: () => q('audit'),
}))

const ALL = ['workspace:read', 'agent:read', 'workflow:read', 'approval:read', 'trigger:read', 'knowledge:read', 'usage:read', 'audit:read', 'agent:create', 'workflow:create']
const usage = (over = {}) => ({
  resources: [
    { resource: 'workflow_executions', kind: 'monthly', used: 90, reserved: 0, limit: 100, remaining: 10, percent: 90, level: 'critical' },
    { resource: 'tool_calls', kind: 'monthly', used: 5, reserved: 0, limit: 200, remaining: 195, percent: 2.5, level: 'ok' },
    { resource: 'agents', kind: 'static', used: 1, reserved: 0, limit: 3, remaining: 2, percent: 33, level: 'ok' },
  ], ...over,
})
const wrap = () => render(<MemoryRouter><DashboardPage /></MemoryRouter>)

beforeEach(() => {
  h.perms = new Set(ALL)
  h.overview.mockReset()
  h.state = {
    agents: { data: [{ id: 'a', status: 'published' }, { id: 'b', status: 'draft' }] },
    workflows: { data: [{ id: 'w', status: 'published' }, { id: 'x', status: 'draft' }, { id: 'y', status: 'published' }] },
    approvals: { data: { total: 4, items: [] } },
    triggers: { data: [{ id: 't', state: 'active', nextRunAt: '2027-01-01T10:00:00Z' }, { id: 'u', state: 'paused', nextRunAt: null }] },
    kbs: { data: [{ id: 'k', documentCount: 3, storageBytes: 2048 }, { id: 'l', documentCount: 2, storageBytes: 1024 }] },
    overview: { data: { total: 10, running: 2, completed: 6, failed: 1, queued: 1, retrying: 0, cancelled: 0,
      recent: [{ id: '11111111-aaaa', status: 'completed', createdAt: '2026-12-01T10:00:00Z' }] } },
    usage: { data: usage() },
    audit: { data: { total: 1, items: [{ id: 'e1', action: 'workspace.updated', createdAt: '2026-12-01T10:00:00Z' }] } },
  }
})

describe('DashboardPage', () => {
  it('shows real metrics from every module and links each tile to its page', () => {
    wrap()
    const v = (label: string) => screen.getByTestId(`tile-${label}`).textContent
    expect(v('Agents')).toBe('2')
    expect(v('Active workflows')).toBe('2')
    expect(v('Pending approvals')).toBe('4')
    expect(v('Scheduled automations')).toBe('1')
    expect(v('Knowledge bases')).toBe('2')
    expect(v('Executions')).toBe('10')
    expect(v('Running now')).toBe('2')
    expect(v('Successful')).toBe('6')
    expect(v('Failed')).toBe('1')
    expect(screen.getByText('60% succeeded')).toBeTruthy()
    expect(screen.getByText('5 documents · 3.0 KB')).toBeTruthy()
    expect(screen.getByLabelText('Agents: open').getAttribute('href')).toBe('/agents')
    expect(screen.getByLabelText('Failed: open').getAttribute('href')).toBe('/executions?status=failed')
    expect(screen.getByLabelText('Pending approvals: open').getAttribute('href')).toBe('/approvals')
  })

  it('shows remaining quota, a threshold warning, recent executions and activity', () => {
    wrap()
    expect(screen.getByTestId('dash-quota-warning').textContent).toContain('workflow executions this month: 90%')
    expect(screen.getByText('10 left')).toBeTruthy()
    expect(screen.getByRole('progressbar', { name: 'workflow executions this month usage' }).getAttribute('aria-valuenow')).toBe('90')
    expect(screen.queryByText('agents')).toBeNull()                                     // only monthly allowances here
    expect(screen.getByText('11111111')).toBeTruthy()
    expect(screen.getByText('workspace.updated')).toBeTruthy()
  })

  it('date range filter re-queries with a matching window', () => {
    wrap()
    const win = (call: unknown[]) => {
      const p = call[0] as { from: string; to: string }
      return Math.round((Date.parse(p.to) - Date.parse(p.from)) / 86_400_000)
    }
    expect(win(h.overview.mock.calls.at(-1)!)).toBe(7)
    fireEvent.change(screen.getByLabelText('Period'), { target: { value: '30' } })
    expect(win(h.overview.mock.calls.at(-1)!)).toBe(30)
    fireEvent.change(screen.getByLabelText('Period'), { target: { value: '1' } })
    expect(win(h.overview.mock.calls.at(-1)!)).toBe(1)
  })

  it('shows helpful empty states', () => {
    h.state.overview = { data: { total: 0, running: 0, completed: 0, failed: 0, queued: 0, retrying: 0, cancelled: 0, recent: [] } }
    h.state.agents = { data: [] }
    h.state.audit = { data: { total: 0, items: [] } }
    h.state.usage = { data: usage({ resources: [] }) }
    wrap()
    expect(screen.getByText('No agents yet')).toBeTruthy()
    expect(screen.getByTestId('recent-empty').textContent).toContain('Run a workflow')
    expect(screen.getByText('No activity recorded yet.')).toBeTruthy()
    expect(screen.getByText('Your plan has no monthly limits.')).toBeTruthy()
  })

  it('shows skeletons while loading', () => {
    h.state = Object.fromEntries(Object.keys(h.state).map((k) => [k, { isLoading: true }]))
    wrap()
    expect(screen.getAllByTestId('skeleton').length).toBeGreaterThan(4)
  })

  it('degrades per tile on errors instead of failing the page', () => {
    h.state.agents = { error: new Error('boom') }
    h.state.overview = { error: new Error('boom') }
    wrap()
    expect(screen.getAllByText('Unavailable').length).toBeGreaterThanOrEqual(5)
    expect(screen.getByTestId('tile-Active workflows').textContent).toBe('2')           // others unaffected
    expect(screen.getByText('Could not load executions.')).toBeTruthy()
  })

  it('only renders modules the role can read', () => {
    h.perms = new Set(['workspace:read', 'agent:read'])
    wrap()
    expect(screen.getByTestId('tile-Agents')).toBeTruthy()
    for (const hidden of ['Pending approvals', 'Active workflows', 'Executions', 'Knowledge bases']) expect(screen.queryByTestId(`tile-${hidden}`)).toBeNull()
    expect(screen.queryByText('Monthly usage & remaining quota')).toBeNull()
    expect(screen.queryByText('Recent workspace activity')).toBeNull()
    expect(screen.queryByText('New workflow')).toBeNull()
  })

  it('explains when the role has no module access', () => {
    h.perms = new Set(['workspace:read'])
    wrap()
    expect(screen.getByText(/does not include access to the workforce modules/)).toBeTruthy()
    expect(within(document.body).queryByText('Monthly usage & remaining quota')).toBeNull()
  })
})
