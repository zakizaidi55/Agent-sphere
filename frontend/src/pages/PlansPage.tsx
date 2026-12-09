import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { apiErrorMessage, useChangePlan, usePlans, useSubscription, useWorkspace } from '@/features/workspace/api'
import { canManage, formatLimit, isOwner } from '@/features/workspace/helpers'
import { resourceLabel } from '@/lib/quota-events'
import type { PlanRead } from '@/types/workspace'
import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

export function PlansPage() {
  const { data, isLoading, error } = usePlans()
  const { data: ws } = useWorkspace()
  const { data: sub } = useSubscription()
  const change = useChangePlan()
  const [target, setTarget] = useState<PlanRead | null>(null)
  const [problem, setProblem] = useState<{ message: string; blockers?: { resource: string; current: number; newLimit: number }[] } | null>(null)
  const [done, setDone] = useState<string | null>(null)

  if (isLoading) return <div className="p-8"><Loader2 className="h-5 w-5 animate-spin" /></div>
  if (error || !data) return <p role="alert" className="p-8 text-sm text-destructive">{apiErrorMessage(error)}</p>

  const mayChange = ws ? isOwner(ws.role) : false
  const providers = (p: PlanRead) => (p.features.providers ? p.features.providers.join(', ') : 'all')

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-8">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">Plans</h1>
          <p className="text-sm text-muted-foreground">Compare limits and features. Current plan: <strong>{data.plans.find((p) => p.key === data.currentPlanKey)?.name}</strong></p>
        </div>
        <Link to="/usage"><Button variant="outline">Usage</Button></Link>
      </div>

      <div data-testid="billing-notice" className="rounded-md border bg-muted/40 p-3 text-sm">
        {data.billing.message}{' '}
        {!data.billing.paymentProviderConfigured && 'There is no payment method, invoice or billing history because no payment provider is connected.'}
        {!data.billing.selfServicePlanChange && ' Plan changes are handled by a platform administrator for this deployment.'}
      </div>
      {done && <p role="status" className="rounded-md border border-green-600/40 bg-green-600/10 p-3 text-sm">{done}</p>}

      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full text-sm">
          <thead className="bg-muted text-left">
            <tr>
              <th className="p-3">Limit</th>
              {data.plans.map((p) => (
                <th key={p.key} className={`p-3 ${p.key === data.currentPlanKey ? 'bg-primary/10' : ''}`}>
                  <div className="font-semibold">{p.name}</div>
                  {p.key === data.currentPlanKey && <Badge variant="success">current</Badge>}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.limitKeys.map((k) => (
              <tr key={k} className="border-t">
                <td className="p-3 text-muted-foreground">{resourceLabel(k)}</td>
                {data.plans.map((p) => (
                  <td key={p.key} className={`p-3 ${p.key === data.currentPlanKey ? 'bg-primary/5' : ''}`}>
                    {formatLimit(k, p.limits[k])}
                  </td>
                ))}
              </tr>
            ))}
            <tr className="border-t">
              <td className="p-3 text-muted-foreground">Integrations</td>
              {data.plans.map((p) => <td key={p.key} className="p-3 text-xs">{providers(p)}</td>)}
            </tr>
            <tr className="border-t">
              <td className="p-3 text-muted-foreground">Warning thresholds</td>
              {data.plans.map((p) => <td key={p.key} className="p-3 text-xs">{p.warningThresholds.join('% / ')}%</td>)}
            </tr>
            <tr className="border-t">
              <td className="p-3" />
              {data.plans.map((p) => (
                <td key={p.key} className="p-3">
                  {p.key === data.currentPlanKey ? (
                    <span className="text-xs text-muted-foreground">Your plan</span>
                  ) : (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={!mayChange || !data.billing.selfServicePlanChange}
                      title={!mayChange ? 'Only the workspace owner can change the plan' : undefined}
                      onClick={() => { setProblem(null); setTarget(p) }}
                    >
                      Switch to {p.name}
                    </Button>
                  )}
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>
      {ws && !mayChange && (
        <p className="text-xs text-muted-foreground">
          {canManage(ws.role) ? 'Only the workspace owner can change the plan.' : 'Ask a workspace owner to change the plan.'}
        </p>
      )}

      <section>
        <h2 className="mb-2 text-sm font-semibold">Subscription history</h2>
        {sub?.history.length ? (
          <ul className="space-y-1 text-xs">
            {sub.history.map((h) => (
              <li key={h.id} className="rounded border p-2">
                <span className="font-medium">{h.planKey}</span> · {h.isCurrent ? 'current' : 'ended'} · from {new Date(h.effectiveAt).toLocaleString()}
                {h.reason && <span className="text-muted-foreground"> — {h.reason}</span>}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-xs text-muted-foreground">No plan changes recorded yet.</p>
        )}
      </section>

      {target && (
        <Dialog open onOpenChange={(o) => !o && setTarget(null)}>
          <DialogHeader>
            <DialogTitle>Switch to {target.name}?</DialogTitle>
            <DialogDescription>
              The change takes effect immediately and no payment is processed. Limits change right away; nothing is deleted.
            </DialogDescription>
          </DialogHeader>
          {problem && (
            <div role="alert" className="space-y-1 text-sm text-destructive">
              <p>{problem.message}</p>
              {problem.blockers?.map((b) => (
                <p key={b.resource} className="text-xs">
                  {resourceLabel(b.resource)}: {b.current.toLocaleString()} in use, {target.name} allows {b.newLimit.toLocaleString()}.
                </p>
              ))}
            </div>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => setTarget(null)}>Cancel</Button>
            <Button
              disabled={change.isPending}
              onClick={async () => {
                setProblem(null)
                try {
                  const r = await change.mutateAsync({ planKey: target.key })
                  setDone(
                    `Plan ${r.direction}: ${r.from} → ${r.to}.` +
                      (r.warnings.length ? ` ${r.warnings.length} monthly allowance(s) are already above the new limit until the month resets.` : ''),
                  )
                  setTarget(null)
                } catch (e) {
                  const err = e as { detail?: { message?: string; details?: { resource: string; current: number; newLimit: number }[] } }
                  setProblem({ message: apiErrorMessage(e), blockers: err.detail?.details })
                }
              }}
            >
              {change.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Confirm change
            </Button>
          </DialogFooter>
        </Dialog>
      )}
    </div>
  )
}
