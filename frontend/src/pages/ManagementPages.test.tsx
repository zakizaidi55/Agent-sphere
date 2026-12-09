import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AgentFormPage } from '@/pages/AgentFormPage'
import { AgentListPage } from '@/pages/AgentListPage'
import { AuditLogsPage } from '@/pages/WorkspaceAdminPages'
import { WorkflowListPage } from '@/pages/WorkflowListPage'

const h = vi.hoisted(() => ({
  perms: new Set<string>(),
  workflows: [] as unknown[],
  agents: [] as unknown[],
  fn: {
    archive: vi.fn(), unarchive: vi.fn(), duplicate: vi.fn(), rename: vi.fn(), del: vi.fn(), create: vi.fn(),
    agentDel: vi.fn(), agentDup: vi.fn(), agentUpdate: vi.fn(), createVersion: vi.fn(), updateAgentAsync: vi.fn(),
  },
  agentDetail: undefined as unknown,
}))

vi.mock('@/app/usePermissions', () => ({
  usePermissions: () => ({ can: (p: string) => h.perms.has(p), isLoading: false, error: null, workspace: undefined }),
}))
vi.mock('@/features/workflows/api', () => ({
  useWorkflows: () => ({ data: h.workflows, isLoading: false, error: null }),
  useCreateWorkflow: () => ({ mutate: h.fn.create, isPending: false }),
  useArchiveWorkflow: () => ({ mutate: h.fn.archive }),
  useUnarchiveWorkflow: () => ({ mutate: h.fn.unarchive }),
  useDuplicateWorkflow: () => ({ mutate: h.fn.duplicate, isPending: false }),
  useRenameWorkflow: () => ({ mutate: h.fn.rename, isPending: false }),
  useDeleteWorkflow: () => ({ mutate: h.fn.del, isPending: false }),
}))
vi.mock('@/features/agents/api', () => ({
  useAgents: () => ({ data: h.agents, isLoading: false, error: null }),
  useDeleteAgent: () => ({ mutate: h.fn.agentDel, isPending: false }),
  useDuplicateAgent: () => ({ mutate: h.fn.agentDup, isPending: false }),
  useUpdateAgent: () => ({ mutate: h.fn.agentUpdate, mutateAsync: h.fn.updateAgentAsync, isPending: false, error: null }),
  useCreateAgent: () => ({ mutate: vi.fn(), isPending: false, error: null }),
  useCreateAgentVersion: () => ({ mutateAsync: h.fn.createVersion, isPending: false, error: null }),
  useAgent: () => ({ data: h.agentDetail, isLoading: false, error: null }),
}))
vi.mock('@/features/tools/api', () => ({
  useToolCatalog: () => ({ data: { tools: [{ key: 'slack.post_message', name: 'Send Slack message', description: 'Post', category: 'slack', version: '1', provider: 'slack', risk: 'write', settingsSchema: { properties: { allowedChannels: { type: 'array' } } } }], categories: [] }, isLoading: false, error: null }),
  useConnections: () => ({ data: [{ id: 'c1', provider: 'slack', name: 'Team Slack', status: 'active', scope: 'tenant' }] }),
  apiErrorMessage: (e: Error) => e.message,
}))
vi.mock('@/features/knowledge/api', () => ({
  useKnowledgeBases: () => ({ data: [{ id: 'kb1', name: 'Handbook', enabled: true, status: 'ready', documentCount: 1, chunkCount: 2, retrievalSettings: {} }], isLoading: false, error: null }),
}))
vi.mock('@/features/workspace/api', () => ({
  useWorkspace: () => ({ data: { id: 'w', name: 'Acme', role: 'member' }, isLoading: false, error: null }),
  useAuditLogs: () => ({ data: { items: [], total: 0 }, isLoading: false, error: null }),
  apiErrorMessage: (e: Error) => e.message,
}))

const wf = (over: object) => ({ id: 'w1', name: 'Onboarding', description: 'Welcome flow', status: 'published', latestVersion: 2, publishedVersion: 1,
  updatedAt: '2026-12-01T00:00:00Z', createdAt: '2026-12-01T00:00:00Z', ...over })
const ag = (over: object) => ({ id: 'a1', tenant_id: 't', name: 'Support Agent', description: 'Handles support', status: 'published', created_by: 'u',
  published_version_number: 1, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', ...over })

function Loc() { return <div data-testid="loc">{useLocation().pathname}</div> }
const mount = (ui: React.ReactNode, path = '/') => render(
  <QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={[path]}>
    <Routes><Route path="*" element={<>{ui}<Loc /></>} /></Routes></MemoryRouter></QueryClientProvider>)

const MANAGER = ['workflow:create', 'workflow:update', 'workflow:delete', 'agent:create', 'agent:update', 'agent:delete', 'audit:read']

beforeEach(() => {
  h.perms = new Set(MANAGER)
  Object.values(h.fn).forEach((f) => f.mockReset())
  h.workflows = [wf({}), wf({ id: 'w2', name: 'Billing sync', description: 'Nightly', status: 'draft', publishedVersion: null }),
    wf({ id: 'w3', name: 'Old flow', status: 'archived' })]
  h.agents = [ag({}), ag({ id: 'a2', name: 'Sales Agent', description: 'Leads', status: 'draft' }), ag({ id: 'a3', name: 'Retired Agent', status: 'archived' })]
})

describe('WorkflowListPage', () => {
  it('hides archived workflows by default; filter and search narrow the list', () => {
    mount(<WorkflowListPage />)
    expect(screen.getByText('Onboarding')).toBeTruthy()
    expect(screen.queryByText('Old flow')).toBeNull()
    fireEvent.change(screen.getByLabelText('Filter workflows'), { target: { value: 'archived' } })
    expect(screen.getByText('Old flow')).toBeTruthy()
    expect(screen.queryByText('Onboarding')).toBeNull()
    fireEvent.change(screen.getByLabelText('Filter workflows'), { target: { value: 'all' } })
    fireEvent.change(screen.getByLabelText('Search workflows'), { target: { value: 'nightly' } })
    expect(screen.getByText('Billing sync')).toBeTruthy()
    expect(screen.queryByText('Onboarding')).toBeNull()
    fireEvent.change(screen.getByLabelText('Search workflows'), { target: { value: 'zzz' } })
    expect(screen.getByText('No workflows match your filters.')).toBeTruthy()
  })

  it('duplicates, archives and restores through the API hooks', () => {
    mount(<WorkflowListPage />)
    fireEvent.click(screen.getByLabelText('Duplicate Onboarding'))
    expect(h.fn.duplicate).toHaveBeenCalledWith('w1')
    fireEvent.click(screen.getByLabelText('Archive Onboarding'))
    expect(h.fn.archive).toHaveBeenCalledWith('w1')
    fireEvent.change(screen.getByLabelText('Filter workflows'), { target: { value: 'archived' } })
    fireEvent.click(screen.getByLabelText('Restore Old flow'))
    expect(h.fn.unarchive).toHaveBeenCalledWith('w3')
  })

  it('renames with a form and deletes only after confirmation', () => {
    mount(<WorkflowListPage />)
    fireEvent.click(screen.getByLabelText('Rename Onboarding'))
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Onboarding v2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(h.fn.rename).toHaveBeenCalledWith({ id: 'w1', name: 'Onboarding v2', description: 'Welcome flow' }, expect.anything())
    fireEvent.click(screen.getByLabelText('Delete Onboarding'))
    expect(screen.getByText(/permanently deleted/)).toBeTruthy()
    expect(h.fn.del).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Delete workflow' }))
    expect(h.fn.del).toHaveBeenCalledWith('w1', expect.anything())
  })

  it('role without write permissions sees no mutating controls', () => {
    h.perms = new Set(['workflow:read'])
    mount(<WorkflowListPage />)
    expect(screen.getByText('Onboarding')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /New workflow/ })).toBeNull()
    for (const a of ['Rename', 'Duplicate', 'Archive', 'Delete']) expect(screen.queryByLabelText(`${a} Onboarding`)).toBeNull()
  })

  it('the sidebar deep link opens the create dialog and clears the parameter', async () => {
    mount(<WorkflowListPage />, '/workflows?create=1')
    expect(await screen.findByText('Create workflow')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Fresh' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    expect(h.fn.create).toHaveBeenCalledWith({ name: 'Fresh', description: '' })
  })

  it('empty state when there are no workflows', () => {
    h.workflows = []
    mount(<WorkflowListPage />)
    expect(screen.getByTestId('workflows-empty')).toBeTruthy()
  })
})

describe('AgentListPage', () => {
  it('filters by status and search, with archive/restore/duplicate/delete actions', () => {
    mount(<AgentListPage />)
    expect(screen.queryByText('Retired Agent')).toBeNull()
    fireEvent.change(screen.getByLabelText('Filter agents'), { target: { value: 'draft' } })
    expect(screen.getByText('Sales Agent')).toBeTruthy()
    expect(screen.queryByText('Support Agent')).toBeNull()
    fireEvent.change(screen.getByLabelText('Filter agents'), { target: { value: 'all' } })
    fireEvent.change(screen.getByLabelText('Search agents'), { target: { value: 'leads' } })
    expect(screen.getByText('Sales Agent')).toBeTruthy()
    fireEvent.click(screen.getByLabelText('Archive Sales Agent'))
    expect(h.fn.agentUpdate).toHaveBeenCalledWith({ agentId: 'a2', payload: { status: 'archived' } })
    fireEvent.click(screen.getByLabelText('Duplicate Sales Agent'))
    expect(h.fn.agentDup).toHaveBeenCalledWith('a2')
    expect(screen.getByLabelText('Edit Sales Agent').getAttribute('href')).toBe('/agents/a2/edit')
    fireEvent.click(screen.getByLabelText('Delete Sales Agent'))
    expect(h.fn.agentDel).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Delete agent' }))
    expect(h.fn.agentDel).toHaveBeenCalledWith('a2')
  })

  it('viewers get a read-only list', () => {
    h.perms = new Set(['agent:read'])
    mount(<AgentListPage />)
    expect(screen.queryByText('Create agent')).toBeNull()
    expect(screen.queryByLabelText('Delete Support Agent')).toBeNull()
    expect(screen.queryByLabelText('Edit Support Agent')).toBeNull()
  })
})

describe('Agent edit (new version)', () => {
  beforeEach(() => {
    h.agentDetail = {
      agent: { id: 'a1', name: 'Support Agent', description: 'Handles support', status: 'published' },
      draft: {
        id: 'v2', agent_id: 'a1', version_number: 2, status: 'draft', role: 'assistant', system_prompt: 'Be kind', model_provider: 'openai',
        model_name: 'gpt-4o-mini', temperature: 0.3, max_tokens: 512, timeout: 30, input_schema: {}, output_schema: {},
        configuration: { user_prompt: 'Answer {input}', autoRetrieve: false },
        tools: [{ id: 't1', tool_key: 'slack.post_message', permissions: ['read', 'write'],
          configuration: { connectionId: 'c1', settings: { allowedChannels: ['C0123456789'] }, approval: { mode: 'always' }, limits: { maxCalls: 2 } } }],
        knowledge_bases: [{ id: 'k1', knowledge_base_id: 'kb1', retrieval_configuration: { topK: 3 } }],
      },
    }
    h.fn.createVersion.mockResolvedValue({})
    h.fn.updateAgentAsync.mockResolvedValue({})
  })

  it('edit route pre-fills everything and posts a new version', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/agents/a1/edit']}>
          <Routes>
            <Route path="/agents/:agentId/edit" element={<AgentFormPage />} />
            <Route path="/agents/:agentId" element={<div>detail page</div>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Edit agent')).toBeTruthy()
    expect((screen.getByLabelText('Name') as HTMLInputElement).value).toBe('Support Agent')
    expect((screen.getByLabelText('System instructions') as HTMLTextAreaElement).value).toBe('Be kind')
    expect((screen.getByLabelText('Enable Send Slack message') as HTMLInputElement).checked).toBe(true)
    expect((screen.getByLabelText('Access') as HTMLSelectElement).value).toBe('read_write')
    expect((screen.getByLabelText('Use Handbook') as HTMLInputElement).checked).toBe(true)
    expect((screen.getByLabelText('Top-K (override)') as HTMLInputElement).value).toBe('3')
    expect((screen.getByLabelText(/Always search before answering/) as HTMLInputElement).checked).toBe(false)

    fireEvent.change(screen.getByLabelText('System instructions'), { target: { value: 'Be concise' } })
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Support Agent v2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save as new version' }))
    await waitFor(() => expect(h.fn.createVersion).toHaveBeenCalled())
    const { agentId, version } = h.fn.createVersion.mock.calls[0][0]
    expect(agentId).toBe('a1')
    expect(version.system_prompt).toBe('Be concise')
    expect(version.configuration).toEqual({ user_prompt: 'Answer {input}', autoRetrieve: false })
    expect(version.tools).toEqual([{ tool_key: 'slack.post_message', permissions: ['read', 'write'], configuration: {
      connectionId: 'c1', settings: { allowedChannels: ['C0123456789'] }, approval: { mode: 'always' }, limits: { maxCalls: 2 } } }])
    expect(version.knowledge_bases).toEqual([{ knowledge_base_id: 'kb1', retrieval_configuration: { topK: 3 } }])
    expect(h.fn.updateAgentAsync).toHaveBeenCalledWith({ agentId: 'a1', payload: { name: 'Support Agent v2', description: 'Handles support' } })
    expect(await screen.findByText('detail page')).toBeTruthy()
  })
})

describe('AuditLogsPage', () => {
  it('is restricted to roles with audit access', () => {
    h.perms = new Set(['workspace:read'])
    mount(<AuditLogsPage />)
    expect(screen.getByRole('alert').textContent).toContain('owners and admins')
    h.perms = new Set(['audit:read'])
    mount(<AuditLogsPage />)
    expect(screen.getAllByText('No activity recorded.').length).toBeGreaterThan(0)
    expect(within(document.body).getAllByText('Audit Logs').length).toBeGreaterThan(0)
  })
})
