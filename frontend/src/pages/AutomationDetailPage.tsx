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
import { Input } from '@/components/ui/input'
import {
  apiErrorMessage,
  useDeleteTrigger,
  useRotateSecret,
  useTrigger,
  useTriggerAction,
  useTriggerRuns,
  useWebhookDeliveries,
} from '@/features/automation/api'
import { SecretRevealDialog } from '@/features/automation/SecretRevealDialog'
import { describeSchedule } from '@/features/automation/schedule-form'
import {
  absoluteWebhookUrl,
  fmt,
  statusVariant,
  TriggerStateBadge,
} from '@/features/automation/TriggerBadges'
import { TriggerFormDialog } from '@/features/automation/TriggerFormDialog'
import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

export function AutomationDetailPage() {
  const { triggerId } = useParams<{ triggerId: string }>()
  const navigate = useNavigate()
  const { data: trigger, isLoading, error } = useTrigger(triggerId)
  const { data: runs } = useTriggerRuns(triggerId)
  const { data: deliveries } = useWebhookDeliveries(triggerId, trigger?.type === 'webhook')
  const [editOpen, setEditOpen] = useState(false)
  const [rotateOpen, setRotateOpen] = useState(false)
  const [grace, setGrace] = useState('3600')
  const [revealed, setRevealed] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  const onError = (e: Error) => setMessage(apiErrorMessage(e))
  const { mutate: act, isPending: acting } = useTriggerAction({ onError, onSuccess: () => setMessage(null) })
  const { mutate: rotate, isPending: rotating } = useRotateSecret({
    onError,
    onSuccess: (t) => {
      setRotateOpen(false)
      setMessage(null)
      if (t.secret) setRevealed(t.secret)
    },
  })
  const { mutate: remove, isPending: removing } = useDeleteTrigger({
    onError,
    onSuccess: () => navigate('/automation'),
  })

  if (isLoading) {
    return (
      <div className="flex justify-center py-24">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    )
  }
  if (error || !trigger) {
    return (
      <div className="mx-auto max-w-3xl p-8 text-sm">
        <p role="alert" className="text-destructive">
          {error ? apiErrorMessage(error) : 'Trigger not found'}
        </p>
        <Link to="/automation" className="underline">
          Back to automation
        </Link>
      </div>
    )
  }

  const wh = trigger.webhook
  const nodeOwned = trigger.source === 'node'

  return (
    <div className="mx-auto max-w-5xl space-y-6 p-8">
      <div className="flex items-start justify-between">
        <div>
          <Link to="/automation" className="text-xs text-muted-foreground underline">
            ← Automation
          </Link>
          <h1 className="mt-1 flex items-center gap-2 text-xl font-semibold">
            {trigger.name}
            <Badge variant="outline">{trigger.type}</Badge>
            <TriggerStateBadge state={trigger.state} reason={trigger.disabledReason} />
          </h1>
          <p className="text-sm text-muted-foreground">
            Workflow:{' '}
            <Link to={`/workflows/${trigger.workflowId}`} className="underline">
              {trigger.workflowName ?? trigger.workflowId}
            </Link>
            {nodeOwned && ' · defined by a trigger node (edit it in the builder and republish)'}
          </p>
        </div>
        <div className="flex flex-wrap justify-end gap-2">
          {trigger.state === 'active' && trigger.type === 'schedule' && (
            <Button size="sm" variant="outline" disabled={acting} onClick={() => act({ id: trigger.id, action: 'pause' })}>
              Pause
            </Button>
          )}
          {trigger.state === 'paused' && (
            <Button size="sm" variant="outline" disabled={acting} onClick={() => act({ id: trigger.id, action: 'resume' })}>
              Resume
            </Button>
          )}
          {(trigger.state === 'disabled' || trigger.state === 'completed') && (
            <Button size="sm" variant="outline" disabled={acting} onClick={() => act({ id: trigger.id, action: 'enable' })}>
              Enable
            </Button>
          )}
          {trigger.state !== 'disabled' && (
            <Button size="sm" variant="outline" disabled={acting} onClick={() => act({ id: trigger.id, action: 'disable' })}>
              Disable
            </Button>
          )}
          {!nodeOwned && (
            <>
              <Button size="sm" variant="outline" onClick={() => setEditOpen(true)}>
                Edit
              </Button>
              <Button
                size="sm"
                variant="destructive"
                disabled={removing}
                onClick={() => {
                  if (window.confirm('Delete this trigger? Its run history is deleted too.')) remove(trigger.id)
                }}
              >
                Delete
              </Button>
            </>
          )}
        </div>
      </div>

      {message && (
        <p role="alert" className="text-sm text-destructive">
          {message}
        </p>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Overview</CardTitle>
        </CardHeader>
        <CardContent className="grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
          {trigger.type === 'schedule' && (
            <>
              <div className="col-span-2">
                <div className="text-xs text-muted-foreground">Schedule</div>
                {describeSchedule(trigger.config)}
              </div>
              <div>
                <div className="text-xs text-muted-foreground">Next run</div>
                {fmt(trigger.nextRunAt)}
              </div>
            </>
          )}
          {trigger.type === 'event' && (
            <div className="col-span-2">
              <div className="text-xs text-muted-foreground">Event</div>
              <span className="font-mono">{String(trigger.config.eventType)}</span>
              {Object.keys((trigger.config.filters as object) ?? {}).length > 0 && (
                <span className="ml-1 text-xs text-muted-foreground">
                  filters: {JSON.stringify(trigger.config.filters)}
                </span>
              )}
            </div>
          )}
          <div>
            <div className="text-xs text-muted-foreground">Last run</div>
            {fmt(trigger.lastRunAt)}{' '}
            {trigger.lastRunStatus && (
              <Badge variant={statusVariant(trigger.lastRunStatus)}>{trigger.lastRunStatus}</Badge>
            )}
          </div>
          <div>
            <div className="text-xs text-muted-foreground">Total runs</div>
            {trigger.runCount}
          </div>
          <div>
            <div className="text-xs text-muted-foreground">Consecutive failures</div>
            {trigger.consecutiveFailures}
          </div>
        </CardContent>
      </Card>

      {wh && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Webhook endpoint</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex items-center gap-2">
              <Input readOnly value={absoluteWebhookUrl(wh.path)} aria-label="Webhook URL" className="font-mono text-xs" />
              <Button
                size="sm"
                variant="outline"
                onClick={() => void navigator.clipboard?.writeText(absoluteWebhookUrl(wh.path))}
              >
                Copy
              </Button>
            </div>
            <div className="text-xs text-muted-foreground">
              Methods: {(trigger.config.allowedMethods as string[] | undefined)?.join(', ') ?? 'POST'} ·
              Auth:{' '}
              {trigger.config.authMode === 'secret'
                ? `${wh.secretHeader}: <secret>`
                : `${wh.timestampHeader} + ${wh.signatureHeader}: v1=HMAC_SHA256(secret, "<timestamp>.<body>")`}{' '}
              · Optional <span className="font-mono">Idempotency-Key</span> header prevents duplicate runs.
            </div>
            <div className="flex items-center gap-3 text-xs text-muted-foreground">
              <span>
                Secret: {wh.hasSecret ? 'configured (hidden)' : 'none'} · last rotated {fmt(wh.secretRotatedAt)}
              </span>
              {wh.previousSecretValidUntil && (
                <Badge variant="warning">previous secret valid until {fmt(wh.previousSecretValidUntil)}</Badge>
              )}
              <Button size="sm" variant="outline" onClick={() => setRotateOpen(true)}>
                Rotate secret
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Execution history</CardTitle>
        </CardHeader>
        <CardContent>
          {runs?.length === 0 && <p className="text-sm text-muted-foreground">No runs yet.</p>}
          <table className="w-full text-left text-xs">
            <thead className="text-muted-foreground">
              <tr>
                <th className="py-1">Fired</th>
                <th>Scheduled for</th>
                <th>Result</th>
                <th>Execution</th>
                <th>Note</th>
              </tr>
            </thead>
            <tbody>
              {runs?.map((r) => (
                <tr key={r.id} className="border-t">
                  <td className="py-1.5">{fmt(r.createdAt)}</td>
                  <td>{fmt(r.scheduledFor)}</td>
                  <td>
                    <Badge variant={statusVariant(r.status)}>{r.status}</Badge>
                  </td>
                  <td>
                    {r.executionId ? (
                      <Link to={`/executions/${r.executionId}`} className="underline">
                        {r.executionStatus ?? 'view'}
                      </Link>
                    ) : (
                      '—'
                    )}
                  </td>
                  <td className="max-w-[240px] truncate" title={r.error ?? undefined}>
                    {r.error ?? ''}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>

      {trigger.type === 'webhook' && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Recent webhook deliveries</CardTitle>
          </CardHeader>
          <CardContent>
            {deliveries?.length === 0 && <p className="text-sm text-muted-foreground">No deliveries yet.</p>}
            <table className="w-full text-left text-xs">
              <thead className="text-muted-foreground">
                <tr>
                  <th className="py-1">Received</th>
                  <th>Method</th>
                  <th>Outcome</th>
                  <th>HTTP</th>
                  <th>Size</th>
                  <th>Source IP</th>
                  <th>Execution</th>
                  <th>Detail</th>
                </tr>
              </thead>
              <tbody>
                {deliveries?.map((d) => (
                  <tr key={d.id} className="border-t align-top">
                    <td className="py-1.5">{fmt(d.receivedAt)}</td>
                    <td>{d.method}</td>
                    <td>
                      <Badge variant={statusVariant(d.outcome)}>{d.outcome}</Badge>
                    </td>
                    <td>{d.statusCode}</td>
                    <td>{d.bodySize} B</td>
                    <td>{d.sourceIp ?? '—'}</td>
                    <td>
                      {d.executionId ? (
                        <Link to={`/executions/${d.executionId}`} className="underline">
                          view
                        </Link>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td className="max-w-[260px]">
                      {d.error && <div className="truncate text-destructive" title={d.error}>{d.error}</div>}
                      {d.payloadPreview && (
                        <details>
                          <summary className="cursor-pointer text-muted-foreground">payload</summary>
                          <pre className="mt-1 max-h-32 overflow-auto rounded bg-muted p-1.5">{d.payloadPreview}</pre>
                        </details>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}

      {editOpen && <TriggerFormDialog open trigger={trigger} onClose={() => setEditOpen(false)} />}

      <Dialog open={rotateOpen} onOpenChange={setRotateOpen}>
        <DialogHeader>
          <DialogTitle>Rotate webhook secret</DialogTitle>
          <DialogDescription>
            A new secret is generated and shown once. Keep the old secret working for a grace period
            so you can roll out the new one without dropping deliveries.
          </DialogDescription>
        </DialogHeader>
        <label className="flex flex-col gap-1.5 text-xs text-muted-foreground">
          Old secret remains valid for (seconds, 0 = revoke immediately)
          <Input type="number" min={0} max={86400} value={grace} onChange={(e) => setGrace(e.target.value)} />
        </label>
        <DialogFooter>
          <Button variant="outline" onClick={() => setRotateOpen(false)}>
            Cancel
          </Button>
          <Button disabled={rotating} onClick={() => rotate({ id: trigger.id, graceSeconds: Number(grace) })}>
            {rotating && <Loader2 className="h-4 w-4 animate-spin" />}
            Rotate
          </Button>
        </DialogFooter>
      </Dialog>
      <SecretRevealDialog secret={revealed} onClose={() => setRevealed(null)} />
    </div>
  )
}
