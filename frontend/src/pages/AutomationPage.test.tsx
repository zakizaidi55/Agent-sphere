import { SecretRevealDialog } from '@/features/automation/SecretRevealDialog'
import { AutomationPage } from '@/pages/AutomationPage'
import type { TriggerRead } from '@/types/trigger'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const act = vi.fn()

const now = new Date('2026-12-08T12:00:00Z').toISOString()
const triggers: TriggerRead[] = [
  {
    id: 't-sched',
    workflowId: 'w1',
    workflowName: 'Nightly Report',
    nodeId: null,
    source: 'api',
    type: 'schedule',
    name: 'Morning run',
    state: 'active',
    config: { scheduleType: 'cron', cronExpression: '0 9 * * *', timezone: 'UTC' },
    nextRunAt: '2026-12-09T09:00:00Z',
    lastRunAt: '2026-12-08T09:00:00Z',
    lastRunStatus: 'enqueued',
    runCount: 4,
    consecutiveFailures: 0,
    createdAt: now,
    updatedAt: now,
  },
  {
    id: 't-hook',
    workflowId: 'w1',
    workflowName: 'Nightly Report',
    nodeId: 'hook_1',
    source: 'node',
    type: 'webhook',
    name: 'Orders hook',
    state: 'paused',
    config: { allowedMethods: ['POST'], authMode: 'signature' },
    runCount: 0,
    consecutiveFailures: 0,
    webhook: {
      publicId: 'wh_abc',
      path: '/api/v1/hooks/wh_abc',
      hasSecret: true,
      signatureHeader: 'X-AgentSphere-Signature',
      timestampHeader: 'X-AgentSphere-Timestamp',
      secretHeader: 'X-Webhook-Secret',
    },
    createdAt: now,
    updatedAt: now,
  },
]

vi.mock('@/features/automation/api', () => ({
  useTriggers: () => ({ isLoading: false, data: triggers, error: null }),
  useTriggerAction: () => ({ mutate: act, isPending: false }),
  useCreateTrigger: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdateTrigger: () => ({ mutate: vi.fn(), isPending: false }),
  useEventTypes: () => ({ data: [] }),
  previewSchedule: vi.fn(),
  apiErrorMessage: (e: unknown) => String(e),
}))
vi.mock('@/features/workflows/api', () => ({ useWorkflows: () => ({ data: [] }) }))

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <AutomationPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('AutomationPage', () => {
  beforeEach(() => act.mockClear())

  it('lists real trigger data: schedule timing, webhook endpoint, states', () => {
    renderPage()
    expect(screen.getByText('Morning run')).toBeTruthy()
    expect(screen.getByText('Cron 0 9 * * * (UTC)')).toBeTruthy()
    expect(screen.getByText('enqueued')).toBeTruthy()
    expect(screen.getByText('Orders hook')).toBeTruthy()
    expect(screen.getByText('/api/v1/hooks/wh_abc')).toBeTruthy()
    expect(screen.getByText('from workflow node')).toBeTruthy()
    expect(screen.getByText('paused')).toBeTruthy()
    // Secrets are never part of list data.
    expect(document.body.textContent).not.toMatch(/whsec_/)
  })

  it('pauses an active schedule and resumes a paused trigger via the API hook', () => {
    renderPage()
    fireEvent.click(screen.getByText('Pause'))
    expect(act).toHaveBeenCalledWith({ id: 't-sched', action: 'pause' })
    fireEvent.click(screen.getByText('Resume'))
    expect(act).toHaveBeenCalledWith({ id: 't-hook', action: 'resume' })
  })
})

describe('SecretRevealDialog', () => {
  it('shows the secret once and clears on close', () => {
    const onClose = vi.fn()
    const { rerender } = render(<SecretRevealDialog secret="whsec_demo123" onClose={onClose} />)
    expect(screen.getByTestId('revealed-secret').textContent).toBe('whsec_demo123')
    fireEvent.click(screen.getByText('I have saved it'))
    expect(onClose).toHaveBeenCalled()
    rerender(<SecretRevealDialog secret={null} onClose={onClose} />)
    expect(screen.queryByTestId('revealed-secret')).toBeNull()
  })
})
