import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { approvalErrorMessage, useApprovals } from '@/features/approvals/api'
import {
  approvalStatusVariant,
  assigneeLabel,
  dueLabel,
  fmtDate,
  isOverdue,
} from '@/features/approvals/helpers'
import { useWorkflows } from '@/features/workflows/api'
import type { ApprovalScope } from '@/types/approval'
import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

const TABS: { label: string; scope: ApprovalScope }[] = [
  { label: 'Pending for me', scope: 'inbox' },
  { label: 'Assigned to me', scope: 'assigned' },
  { label: 'My groups', scope: 'group' },
  { label: 'History', scope: 'history' },
  { label: 'All visible', scope: 'all' },
]
const PAGE_SIZE = 25

export function ApprovalInboxPage() {
  const [scope, setScope] = useState<ApprovalScope>('inbox')
  const [status, setStatus] = useState('')
  const [workflowId, setWorkflowId] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(0)
  const { data: workflows } = useWorkflows()
  const { data, isLoading, error } = useApprovals({
    scope,
    status: status || undefined,
    workflowId: workflowId || undefined,
    createdFrom: from ? new Date(from).toISOString() : undefined,
    createdTo: to ? new Date(`${to}T23:59:59`).toISOString() : undefined,
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  })
  const total = data?.total ?? 0

  function changeScope(next: ApprovalScope) {
    setScope(next)
    setPage(0)
    if (next === 'inbox' || next === 'assigned' || next === 'group') setStatus('')
  }

  return (
    <div className="mx-auto max-w-5xl p-8">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">Approvals</h1>
          <p className="text-sm text-muted-foreground">
            Human-in-the-loop requests from running workflows
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link to="/workflows">
            <Button variant="outline">Workflows</Button>
          </Link>
        </div>
      </div>

      <div className="mb-4 flex flex-wrap gap-2" role="tablist">
        {TABS.map((t) => (
          <Button
            key={t.scope}
            role="tab"
            aria-selected={scope === t.scope}
            size="sm"
            variant={scope === t.scope ? 'default' : 'outline'}
            onClick={() => changeScope(t.scope)}
          >
            {t.label}
          </Button>
        ))}
      </div>

      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Select
          aria-label="Filter by status"
          value={status}
          disabled={scope === 'inbox' || scope === 'assigned' || scope === 'group'}
          onChange={(e) => {
            setStatus(e.target.value)
            setPage(0)
          }}
        >
          <option value="">Any status</option>
          {['pending', 'approved', 'rejected', 'cancelled', 'expired'].map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Filter by workflow"
          value={workflowId}
          onChange={(e) => {
            setWorkflowId(e.target.value)
            setPage(0)
          }}
        >
          <option value="">All workflows</option>
          {workflows?.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name}
            </option>
          ))}
        </Select>
        <Input type="date" aria-label="Created from" value={from} onChange={(e) => { setFrom(e.target.value); setPage(0) }} />
        <Input type="date" aria-label="Created to" value={to} onChange={(e) => { setTo(e.target.value); setPage(0) }} />
      </div>

      {error && (
        <p role="alert" className="mb-3 text-sm text-destructive">
          {approvalErrorMessage(error)}
        </p>
      )}
      {isLoading && (
        <div className="flex justify-center py-16">
          <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        </div>
      )}
      {!isLoading && data?.items.length === 0 && (
        <div className="rounded-lg border border-dashed p-16 text-center text-sm text-muted-foreground">
          {scope === 'history' ? 'No decided requests match.' : 'Nothing is waiting for you.'}
        </div>
      )}

      <div className="flex flex-col gap-3">
        {data?.items.map((a) => (
          <Card key={a.id} data-approval-title={a.title}>
            <CardContent className="flex items-start justify-between gap-4 p-4">
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Link to={`/approvals/${a.id}`} className="font-medium hover:underline">
                    {a.title}
                  </Link>
                  <Badge variant={approvalStatusVariant(a.status)}>{a.status}</Badge>
                  {isOverdue(a) && <Badge variant="destructive">overdue</Badge>}
                </div>
                <div className="text-xs text-muted-foreground">
                  {a.workflowName ?? a.workflowId} · requested {fmtDate(a.createdAt)}
                  {a.requestedBy && ` by ${a.requestedBy.name ?? a.requestedBy.email}`}
                </div>
                <div className="text-xs text-muted-foreground">
                  {assigneeLabel(a)} · {a.approvalsReceived}/{a.requiredApprovals} approvals ·{' '}
                  {a.status === 'pending' ? dueLabel(a.dueAt) : `Decided ${fmtDate(a.decidedAt)}`}
                </div>
              </div>
              <Link to={`/approvals/${a.id}`}>
                <Button size="sm" variant={a.canDecide ? 'default' : 'outline'}>
                  {a.canDecide ? 'Review' : 'View'}
                </Button>
              </Link>
            </CardContent>
          </Card>
        ))}
      </div>

      {total > PAGE_SIZE && (
        <div className="mt-4 flex items-center justify-between text-sm">
          <span className="text-muted-foreground">
            {page * PAGE_SIZE + 1}–{Math.min(total, (page + 1) * PAGE_SIZE)} of {total}
          </span>
          <div className="flex gap-2">
            <Button size="sm" variant="outline" disabled={page === 0} onClick={() => setPage(page - 1)}>
              Previous
            </Button>
            <Button size="sm" variant="outline" disabled={(page + 1) * PAGE_SIZE >= total} onClick={() => setPage(page + 1)}>
              Next
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}
