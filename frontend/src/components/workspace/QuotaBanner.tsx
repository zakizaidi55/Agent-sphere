import { Button } from '@/components/ui/button'
import { getQuotaIssue, publishQuotaIssue, resourceLabel, subscribeQuotaIssue } from '@/lib/quota-events'
import { AlertTriangle, X } from 'lucide-react'
import { useSyncExternalStore } from 'react'
import { Link } from 'react-router-dom'

const fmt = (v: number | null | undefined) => (v === null || v === undefined ? 'unlimited' : v.toLocaleString())

/** Global explanation for a blocked operation (plan limit, plan feature, inactive workspace). */
export function QuotaBanner() {
  const issue = useSyncExternalStore(subscribeQuotaIssue, getQuotaIssue)
  if (!issue) return null
  return (
    <div role="alert" data-testid="quota-banner" className="fixed inset-x-0 top-0 z-[60] border-b border-amber-500/60 bg-amber-100 px-4 py-3 text-sm text-amber-950 shadow">
      <div className="mx-auto flex max-w-5xl items-start gap-3">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
        <div className="flex-1 space-y-0.5">
          <p className="font-medium">
            {issue.code === 'quota_exceeded' && 'Plan limit reached — the operation was blocked (not a system error).'}
            {issue.code === 'plan_feature_unavailable' && 'Not included in your plan.'}
            {issue.code === 'workspace_inactive' && 'This workspace is not active.'}
          </p>
          <p>{issue.message}</p>
          {issue.code === 'quota_exceeded' && issue.resource && (
            <p className="text-xs">
              {resourceLabel(issue.resource)}: {fmt(issue.current)} of {fmt(issue.limit)} used
              {issue.requested ? `, ${fmt(issue.requested)} requested` : ''}.
            </p>
          )}
          {issue.suggestedAction && <p className="text-xs">{issue.suggestedAction}</p>}
          <p className="text-xs">
            <Link className="underline" to="/usage">View usage</Link> ·{' '}
            <Link className="underline" to="/plans">Compare plans</Link>
            {issue.code === 'workspace_inactive' && <> · <Link className="underline" to="/workspace">Workspace settings</Link></>}
          </p>
        </div>
        <Button size="icon" variant="ghost" aria-label="Dismiss" onClick={() => publishQuotaIssue(null)}>
          <X className="h-4 w-4" />
        </Button>
      </div>
    </div>
  )
}
