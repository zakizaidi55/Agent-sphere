import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { maskSensitive, prettyJson } from '@/features/workflows/mask'
import { ExecutionDetailPage } from '@/pages/ExecutionDetailPage'

const h = vi.hoisted(() => ({ perms: new Set<string>(), exec: {} as Record<string, unknown> }))
vi.mock('@/app/usePermissions', () => ({ usePermissions: () => ({ can: (p: string) => h.perms.has(p), isLoading: false, error: null }) }))
vi.mock('@/lib/api-client', () => ({
  apiClient: { get: vi.fn(async () => ({ data: { items: [
    { id: 't1', toolKey: 'github.list_repos', status: 'succeeded', agentId: 'ag1', durationMs: 42, approvalId: null },
    { id: 't2', toolKey: 'email.send', status: 'awaiting_approval', agentId: 'ag1', durationMs: null, approvalId: 'ap1' }] } })) },
  getDevAccessToken: () => null,
}))
vi.mock('@/features/workflows/api', () => ({
  useExecution: () => ({ data: h.exec, isLoading: false }),
  useExecutionEvents: () => ({ data: [], isLoading: false }),
  useCancelExecution: () => ({ mutate: vi.fn(), isPending: false }),
  useRetryExecution: () => ({ mutate: vi.fn(), isPending: false }),
}))

const base = () => ({
  id: 'e1', workflowId: 'wf1', workflowName: 'Onboarding', workflowVersionNumber: 3, status: 'failed', retryCount: 3, maxRetries: 3,
  startedAt: '2026-12-01T10:00:00Z', completedAt: '2026-12-01T10:00:07.5Z', currentNodeId: 'agent',
  errorMessage: 'Quota: limit reached for LLM tokens', deadLetteredAt: '2026-12-01T10:00:08Z',
  tokenUsage: { input_tokens: 120, output_tokens: 30 }, estimatedCostUsd: null,
  inputData: { topic: 'refunds', api_key: 'sk-LIVE-123', nested: { Authorization: 'Bearer abc', ok: 1 } },
  outputData: { result: 'done' },
  nodeExecutions: [{ id: 'n1', nodeId: 'agent', nodeType: 'ai_agent', status: 'failed', durationMs: 12, inputData: { password: 'hunter2' }, outputData: null, errorMessage: 'boom' }],
})
const mount = () => render(
  <QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={['/executions/e1']}>
    <Routes><Route path="/executions/:executionId" element={<ExecutionDetailPage />} /></Routes></MemoryRouter></QueryClientProvider>)

beforeEach(() => { h.perms = new Set(['workflow:read', 'workflow:execute', 'tool:read']); h.exec = base() })

describe('mask helpers', () => {
  it('masks secret-looking keys at any depth and truncates long output', () => {
    expect(maskSensitive({ a: 1, api_key: 'x', n: { Authorization: 'y', list: [{ token: 'z', ok: true }] } }))
      .toEqual({ a: 1, api_key: '••••••', n: { Authorization: '••••••', list: [{ token: '••••••', ok: true }] } })
    expect(prettyJson({ s: 'x'.repeat(10_000) }, 100)).toContain('more characters')
  })
})

describe('ExecutionDetailPage', () => {
  it('shows error details, duration, tokens and links to the workflow', () => {
    mount()
    expect(screen.getByTestId('execution-error').textContent).toContain('Quota: limit reached for LLM tokens')
    expect(screen.getByTestId('execution-error').textContent).toContain('Dead-lettered')
    expect(screen.getByTestId('duration').textContent).toBe('7.5 s')
    expect(screen.getByTestId('tokens').textContent).toBe('120 / 30')
    expect(screen.getByRole('link', { name: 'Onboarding (v3)' }).getAttribute('href')).toBe('/workflows/wf1')
  })

  it('does not invent token numbers when none were reported', () => {
    h.exec = { ...base(), tokenUsage: null }
    mount()
    expect(screen.getByTestId('tokens').textContent).toBe('not reported')
  })

  it('inspects input/output with secret values masked', () => {
    mount()
    const input = screen.getByTestId('run-input')
    expect(input.textContent).toContain('refunds')
    expect(input.textContent).not.toContain('sk-LIVE-123')
    expect(input.textContent).not.toContain('Bearer abc')
    expect(input.textContent).toContain('••••••')
    expect(document.body.textContent).not.toContain('hunter2')
    expect(screen.getByText('Node agent: failed (error)')).toBeTruthy()
  })

  it('redacts payloads for roles without the execute permission', () => {
    h.perms = new Set(['workflow:read'])
    mount()
    const input = screen.getByTestId('run-input')
    expect(input.textContent).toContain('requires the “execute workflows” permission')
    expect(input.textContent).not.toContain('refunds')
    expect(screen.getByTestId('run-output').textContent).not.toContain('done')
  })

  it('lists related tool calls with agent and approval links', async () => {
    mount()
    const card = (await screen.findByText('Tool calls and related agents')).closest('div')!.parentElement!
    expect(await within(card).findByText('github.list_repos')).toBeTruthy()
    expect(within(card).getAllByRole('link', { name: 'agent' })[0].getAttribute('href')).toBe('/agents/ag1')
    expect(within(card).getByRole('link', { name: 'approval' }).getAttribute('href')).toBe('/approvals/ap1')
  })

  it('points to the approval inbox when paused', () => {
    h.exec = { ...base(), status: 'waiting_approval', errorMessage: null }
    mount()
    expect(screen.getByRole('status').textContent).toContain('paused for a human decision')
    expect(screen.queryByTestId('execution-error')).toBeNull()
  })
})
