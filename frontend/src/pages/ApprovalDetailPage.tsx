import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Textarea } from '@/components/ui/textarea'
import {
  approvalErrorMessage,
  useAddApprovalComment,
  useApproval,
  useDecideApproval,
} from '@/features/approvals/api'
import {
  approvalStatusVariant,
  assigneeLabel,
  dueLabel,
  EVENT_LABELS,
  fmtDate,
  isOverdue,
} from '@/features/approvals/helpers'
import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'

type Action = 'approve' | 'reject' | 'cancel'

const COPY: Record<Action, { title: string; body: string; confirm: string; variant: 'default' | 'destructive' }> = {
  approve: {
    title: 'Approve this request?',
    body: 'The workflow will resume along its approved path. This cannot be undone.',
    confirm: 'Confirm approval',
    variant: 'default',
  },
  reject: {
    title: 'Reject this request?',
    body: 'The workflow will continue along its rejected path. This cannot be undone.',
    confirm: 'Confirm rejection',
    variant: 'destructive',
  },
  cancel: {
    title: 'Cancel this request?',
    body: 'The waiting workflow execution will be cancelled. This cannot be undone.',
    confirm: 'Cancel request',
    variant: 'destructive',
  },
}

export function ApprovalDetailPage() {
  const { approvalId } = useParams<{ approvalId: string }>()
  const { data: approval, isLoading, error } = useApproval(approvalId)
  const [pending, setPending] = useState<Action | null>(null)
  const [decisionComment, setDecisionComment] = useState('')
  const [comment, setComment] = useState('')
  const [message, setMessage] = useState<string | null>(null)

  const done = () => {
    setPending(null)
    setDecisionComment('')
    setMessage(null)
  }
  const onError = (e: Error) => {
    setPending(null)
    setMessage(approvalErrorMessage(e))
  }
  const approve = useDecideApproval('approve', { onSuccess: done, onError })
  const reject = useDecideApproval('reject', { onSuccess: done, onError })
  const cancel = useDecideApproval('cancel', { onSuccess: done, onError })
  const addComment = useAddApprovalComment({
    onSuccess: () => {
      setComment('')
      setMessage(null)
    },
    onError,
  })
  const mutations = { approve, reject, cancel }
  const busy = approve.isPending || reject.isPending || cancel.isPending

  if (isLoading) {
    return (
      <div className="flex justify-center py-24">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    )
  }
  if (error || !approval) {
    return (
      <div className="mx-auto max-w-3xl p-8 text-sm">
        <p role="alert" className="text-destructive">
          {error ? approvalErrorMessage(error) : 'Approval request not found'}
        </p>
        <Link to="/approvals" className="underline">
          Back to approvals
        </Link>
      </div>
    )
  }

  const isPending = approval.status === 'pending'
  const contextEntries = Object.entries(approval.context ?? {})

  return (
    <div className="mx-auto max-w-4xl space-y-6 p-8">
      <div>
        <Link to="/approvals" className="text-xs text-muted-foreground underline">
          ← Approvals
        </Link>
        <h1 className="mt-1 flex flex-wrap items-center gap-2 text-xl font-semibold">
          {approval.title}
          <Badge variant={approvalStatusVariant(approval.status)}>{approval.status}</Badge>
          {isOverdue(approval) && <Badge variant="destructive">overdue</Badge>}
        </h1>
      </div>

      {message && (
        <p role="alert" className="text-sm text-destructive">
          {message}
        </p>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Requested action</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          <p className="whitespace-pre-wrap">{approval.description || 'No instructions were provided.'}</p>
          {isPending && (
            <div className="flex flex-wrap items-center gap-2 border-t pt-3">
              <Button disabled={!approval.canDecide || busy} onClick={() => setPending('approve')}>
                Approve
              </Button>
              <Button variant="destructive" disabled={!approval.canDecide || busy} onClick={() => setPending('reject')}>
                Reject
              </Button>
              {approval.canCancel && (
                <Button variant="outline" disabled={busy} onClick={() => setPending('cancel')}>
                  Cancel request
                </Button>
              )}
              {!approval.canDecide && approval.blockedReason && (
                <span className="text-xs text-muted-foreground">{approval.blockedReason}</span>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      <div className="grid gap-6 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Request details</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            <Row label="Workflow">
              <Link to={`/workflows/${approval.workflowId}`} className="underline">
                {approval.workflowName ?? approval.workflowId}
              </Link>
            </Row>
            <Row label="Execution">
              <Link to={`/executions/${approval.executionId}`} className="underline">
                {approval.executionId.slice(0, 8)}…
              </Link>{' '}
              {approval.executionStatus && <Badge variant="secondary">{approval.executionStatus}</Badge>}
            </Row>
            <Row label="Approval node">{approval.nodeId}</Row>
            <Row label="Requested by">
              {approval.requestedBy ? approval.requestedBy.name ?? approval.requestedBy.email : 'System / trigger'}
            </Row>
            <Row label="Requested">{fmtDate(approval.createdAt)}</Row>
            <Row label="Due">
              {fmtDate(approval.dueAt)} {isPending && <span className="text-muted-foreground">({dueLabel(approval.dueAt)})</span>}
            </Row>
            <Row label="Approvers">{assigneeLabel(approval)}</Row>
            <Row label="Approvals">
              {approval.approvalsReceived}/{approval.requiredApprovals} required
            </Row>
            <Row label="Self-approval">{approval.allowSelfApproval ? 'Allowed' : 'Not allowed'}</Row>
            {!isPending && (
              <>
                <Row label="Decided">{fmtDate(approval.decidedAt)}</Row>
                <Row label="Decided by">
                  {approval.decidedBy ? approval.decidedBy.name ?? approval.decidedBy.email : '—'}
                </Row>
                {approval.decisionComment && <Row label="Decision comment">{approval.decisionComment}</Row>}
              </>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">Approval context</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            {contextEntries.length === 0 && (
              <p className="text-muted-foreground">The workflow did not attach any data to this request.</p>
            )}
            {contextEntries.map(([key, value]) => (
              <div key={key}>
                <div className="text-xs text-muted-foreground">{key}</div>
                <pre className="overflow-auto rounded bg-muted p-2 text-xs">
                  {typeof value === 'string' ? value : JSON.stringify(value, null, 2)}
                </pre>
              </div>
            ))}
            <p className="text-[11px] text-muted-foreground">Sensitive values are masked by the server.</p>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">History and comments</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <ol className="space-y-2 text-sm">
            {approval.events.map((e) => (
              <li key={e.id} className="border-l-2 pl-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{EVENT_LABELS[e.eventType] ?? e.eventType}</span>
                  <span className="text-xs text-muted-foreground">
                    {e.user ? e.user.name ?? e.user.email : 'system'} · {fmtDate(e.createdAt)}
                  </span>
                </div>
                {e.comment && <p className="whitespace-pre-wrap text-muted-foreground">{e.comment}</p>}
              </li>
            ))}
          </ol>
          <div className="flex flex-col gap-2 border-t pt-3">
            <Textarea
              rows={2}
              aria-label="Add a comment"
              placeholder="Add a comment…"
              value={comment}
              onChange={(e) => setComment(e.target.value)}
            />
            <div className="flex justify-end">
              <Button
                size="sm"
                variant="outline"
                disabled={!comment.trim() || addComment.isPending}
                onClick={() => addComment.mutate({ id: approval.id, comment: comment.trim() })}
              >
                Add comment
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      <Dialog open={pending !== null} onOpenChange={(o) => !o && setPending(null)}>
        {pending && (
          <>
            <DialogHeader>
              <DialogTitle>{COPY[pending].title}</DialogTitle>
              <DialogDescription>{COPY[pending].body}</DialogDescription>
            </DialogHeader>
            <Textarea
              rows={3}
              aria-label="Decision comment"
              placeholder={pending === 'reject' ? 'Reason (recommended)…' : 'Comment (optional)…'}
              value={decisionComment}
              onChange={(e) => setDecisionComment(e.target.value)}
            />
            <DialogFooter>
              <Button variant="outline" onClick={() => setPending(null)}>
                Back
              </Button>
              <Button
                variant={COPY[pending].variant}
                disabled={busy}
                onClick={() => mutations[pending].mutate({ id: approval.id, comment: decisionComment.trim() })}
              >
                {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                {COPY[pending].confirm}
              </Button>
            </DialogFooter>
          </>
        )}
      </Dialog>
    </div>
  )
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-muted-foreground">{label}</span>
      <span className="text-right">{children}</span>
    </div>
  )
}
