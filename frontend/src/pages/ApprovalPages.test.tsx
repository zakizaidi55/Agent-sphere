import { ApprovalDetailPage } from '@/pages/ApprovalDetailPage'
import { ApprovalInboxPage } from '@/pages/ApprovalInboxPage'
import type { ApprovalDetail, ApprovalSummary } from '@/types/approval'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const approveMutate = vi.fn()
const rejectMutate = vi.fn()
const cancelMutate = vi.fn()
const useApprovalsSpy = vi.fn()
let detail: ApprovalDetail

const base: ApprovalSummary = {
  id: 'a1',
  workflowId: 'w1',
  workflowName: 'Refund flow',
  executionId: 'e1234567-0000-0000-0000-000000000000',
  nodeId: 'appr',
  title: 'Approve refund for ACME',
  description: 'Please review the refund.',
  status: 'pending',
  requestedBy: { id: 'u0', email: 'req@example.com', name: 'Rita Requester' },
  assignedUserIds: [],
  assignedRoles: ['admin'],
  requiredApprovals: 2,
  approvalsReceived: 1,
  allowSelfApproval: true,
  dueAt: new Date(Date.now() - 3_600_000).toISOString(),
  createdAt: new Date().toISOString(),
  canDecide: true,
  canCancel: true,
}

vi.mock('@/features/approvals/api', () => ({
  useApprovals: (p: unknown) => {
    useApprovalsSpy(p)
    return { isLoading: false, error: null, data: { items: [base], total: 1 } }
  },
  useApproval: () => ({ isLoading: false, error: null, data: detail }),
  useDecideApproval: (action: string) => ({
    mutate: { approve: approveMutate, reject: rejectMutate, cancel: cancelMutate }[action],
    isPending: false,
  }),
  useAddApprovalComment: () => ({ mutate: vi.fn(), isPending: false }),
  useNotifications: () => ({ data: { unread: 2, items: [] } }),
  useMarkNotificationsRead: () => ({ mutate: vi.fn() }),
  approvalErrorMessage: (e: unknown) => String(e),
}))
vi.mock('@/features/workflows/api', () => ({
  useWorkflows: () => ({ data: [{ id: 'w1', name: 'Refund flow' }] }),
}))

function wrap(ui: React.ReactNode, path = '/') {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('ApprovalInboxPage', () => {
  beforeEach(() => useApprovalsSpy.mockClear())

  it('shows real request data and overdue state', () => {
    wrap(<ApprovalInboxPage />)
    expect(screen.getByText('Approve refund for ACME')).toBeTruthy()
    const card = document.querySelector('[data-approval-title]') as HTMLElement
    expect(within(card).getByText('pending')).toBeTruthy()
    expect(within(card).getByText('overdue')).toBeTruthy()
    expect(screen.getByText(/1\/2 approvals/)).toBeTruthy()
    expect(screen.getByText(/role: admin/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Review' })).toBeTruthy()
  })

  it('switches scope and passes filters to the API', () => {
    wrap(<ApprovalInboxPage />)
    expect(useApprovalsSpy.mock.lastCall?.[0]).toMatchObject({ scope: 'inbox' })
    fireEvent.click(screen.getByRole('tab', { name: 'History' }))
    expect(useApprovalsSpy.mock.lastCall?.[0]).toMatchObject({ scope: 'history' })
    fireEvent.change(screen.getByLabelText('Filter by status'), { target: { value: 'approved' } })
    expect(useApprovalsSpy.mock.lastCall?.[0]).toMatchObject({ scope: 'history', status: 'approved' })
    fireEvent.change(screen.getByLabelText('Filter by workflow'), { target: { value: 'w1' } })
    expect(useApprovalsSpy.mock.lastCall?.[0]).toMatchObject({ workflowId: 'w1' })
    expect((screen.getByLabelText('Filter by status') as HTMLSelectElement).disabled).toBe(false)
  })

  it('disables the status filter for the actionable scopes', () => {
    wrap(<ApprovalInboxPage />)
    expect((screen.getByLabelText('Filter by status') as HTMLSelectElement).disabled).toBe(true)
  })
})

describe('ApprovalDetailPage', () => {
  beforeEach(() => {
    approveMutate.mockClear()
    rejectMutate.mockClear()
    cancelMutate.mockClear()
    detail = {
      ...base,
      context: { 'input.customer': 'ACME', 'input.api_key': '***' },
      onExpire: 'reject',
      executionStatus: 'waiting_approval',
      events: [
        { id: 'ev1', eventType: 'created', data: {}, createdAt: base.createdAt, user: null },
        {
          id: 'ev2',
          eventType: 'comment',
          comment: 'Checking with finance',
          data: {},
          createdAt: base.createdAt,
          user: { id: 'u1', email: 'fin@example.com' },
        },
      ],
    }
  })

  function renderDetail() {
    return wrap(
      <Routes>
        <Route path="/approvals/:approvalId" element={<ApprovalDetailPage />} />
      </Routes>,
      '/approvals/a1',
    )
  }

  it('renders request, masked context, approvers and history', () => {
    renderDetail()
    expect(screen.getByText('Please review the refund.')).toBeTruthy()
    expect(screen.getByText('Refund flow')).toBeTruthy()
    expect(screen.getByText('ACME')).toBeTruthy()
    expect(screen.getByText('***')).toBeTruthy()
    expect(screen.getByText('1/2 required')).toBeTruthy()
    expect(screen.getByText('Request created')).toBeTruthy()
    expect(screen.getByText('Checking with finance')).toBeTruthy()
    expect(screen.getByText('waiting_approval')).toBeTruthy()
  })

  it('requires confirmation before approving, and sends the comment', () => {
    renderDetail()
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }))
    expect(approveMutate).not.toHaveBeenCalled() // nothing until confirmed
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText('Approve this request?')).toBeTruthy()
    fireEvent.change(within(dialog).getByLabelText('Decision comment'), { target: { value: ' ok to go ' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm approval' }))
    expect(approveMutate).toHaveBeenCalledWith({ id: 'a1', comment: 'ok to go' })
  })

  it('confirms rejection and cancellation separately', () => {
    renderDetail()
    fireEvent.click(screen.getByRole('button', { name: 'Reject' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm rejection' }))
    expect(rejectMutate).toHaveBeenCalledWith({ id: 'a1', comment: '' })
    fireEvent.click(screen.getByRole('button', { name: 'Cancel request' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel request' }))
    expect(cancelMutate).toHaveBeenCalledWith({ id: 'a1', comment: '' })
  })

  it('disables decisions and explains why when the user is not allowed', () => {
    detail = { ...detail, canDecide: false, canCancel: false, blockedReason: 'Self-approval is not allowed for this request' }
    renderDetail()
    expect((screen.getByRole('button', { name: 'Approve' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: 'Reject' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByRole('button', { name: 'Cancel request' })).toBeNull()
    expect(screen.getByText('Self-approval is not allowed for this request')).toBeTruthy()
  })

  it('hides actions for decided requests and shows who decided', () => {
    detail = {
      ...detail,
      status: 'approved',
      canDecide: false,
      canCancel: false,
      decidedAt: base.createdAt,
      decidedBy: { id: 'u9', email: 'boss@example.com' },
      decisionComment: 'Fine by me',
    }
    renderDetail()
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(screen.getByText('boss@example.com')).toBeTruthy()
    expect(screen.getByText('Fine by me')).toBeTruthy()
  })
})
