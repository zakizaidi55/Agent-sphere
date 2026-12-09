import { usePermissions } from '@/app/usePermissions'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Select } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { useAgents } from '@/features/agents/api'
import { useApprovals } from '@/features/approvals/api'
import { useTriggers } from '@/features/automation/api'
import { useKnowledgeBases } from '@/features/knowledge/api'
import { useExecutionOverview, useWorkflows } from '@/features/workflows/api'
import { useAuditLogs, useUsageSummary } from '@/features/workspace/api'
import { formatBytes, formatLimit, formatQuantity, sortWarnings } from '@/features/workspace/helpers'
import { resourceLabel } from '@/lib/quota-events'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

const RANGES = [
  { value: '1', label: 'Last 24 hours' },
  { value: '7', label: 'Last 7 days' },
  { value: '30', label: 'Last 30 days' },
]

function Tile({ to, label, value, hint, loading, error }: {
  to: string; label: string; value?: React.ReactNode; hint?: React.ReactNode; loading?: boolean; error?: unknown
}) {
  return (
    <Link to={to} aria-label={`${label}: open`} className="block rounded-lg focus-visible:outline focus-visible:outline-2">
      <Card className="h-full transition-colors hover:bg-muted/40">
        <CardContent className="space-y-1 p-4">
          <p className="text-xs text-muted-foreground">{label}</p>
          {loading ? (
            <Skeleton className="h-7 w-16" />
          ) : error ? (
            <p role="alert" className="text-xs text-destructive">Unavailable</p>
          ) : (
            <p className="text-2xl font-semibold" data-testid={`tile-${label}`}>{value}</p>
          )}
          {!loading && !error && hint && <p className="text-xs text-muted-foreground">{hint}</p>}
        </CardContent>
      </Card>
    </Link>
  )
}

function Section({ title, to, children }: { title: string; to?: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold">{title}</h2>
        {to && <Link to={to} className="text-xs underline">View all</Link>}
      </div>
      {children}
    </section>
  )
}

function statusVariant(s: string): 'success' | 'destructive' | 'warning' | 'secondary' {
  if (s === 'completed') return 'success'
  if (s === 'failed' || s === 'cancelled') return 'destructive'
  if (s === 'running' || s === 'queued' || s === 'retrying' || s === 'waiting_approval') return 'warning'
  return 'secondary'
}

function ExecutionTiles({ days }: { days: number }) {
  const range = useMemo(() => {
    const to = new Date()
    return { from: new Date(to.getTime() - days * 86_400_000).toISOString(), to: to.toISOString() }
    // recomputed only when the range selection changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days])
  const { data, isLoading, error } = useExecutionOverview(range)
  const rate = data && data.total > 0 ? Math.round((data.completed / data.total) * 100) : null
  return (
    <>
      <Tile to="/executions" label="Executions" loading={isLoading} error={error} value={data?.total}
        hint={rate === null ? 'No executions in this range' : `${rate}% succeeded`} />
      <Tile to="/executions?status=running" label="Running now" loading={isLoading} error={error} value={data?.running}
        hint={data ? `${data.queued} queued · ${data.retrying} retrying` : undefined} />
      <Tile to="/executions?status=completed" label="Successful" loading={isLoading} error={error} value={data?.completed} />
      <Tile to="/executions?status=failed" label="Failed" loading={isLoading} error={error} value={data?.failed}
        hint={data && data.cancelled ? `${data.cancelled} cancelled` : undefined} />
    </>
  )
}

function RecentExecutions({ days }: { days: number }) {
  const range = useMemo(() => {
    const to = new Date()
    return { from: new Date(to.getTime() - days * 86_400_000).toISOString(), to: to.toISOString() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days])
  const { data, isLoading, error } = useExecutionOverview(range)
  return (
    <Section title="Recent executions" to="/executions">
      {isLoading ? <Skeleton className="h-24 w-full" /> : error ? (
        <p role="alert" className="text-sm text-destructive">Could not load executions.</p>
      ) : !data || data.recent.length === 0 ? (
        <Card><CardContent className="p-6 text-center text-sm text-muted-foreground" data-testid="recent-empty">
          No executions in this period. <Link className="underline" to="/workflows">Run a workflow</Link> to see activity here.
        </CardContent></Card>
      ) : (
        <ul className="divide-y rounded-lg border text-sm">
          {data.recent.slice(0, 6).map((e) => (
            <li key={e.id}>
              <Link to={`/executions/${e.id}`} className="flex items-center justify-between gap-2 p-3 hover:bg-muted/40">
                <span className="font-mono text-xs">{e.id.slice(0, 8)}</span>
                <Badge variant={statusVariant(e.status)}>{e.status.replace('_', ' ')}</Badge>
                <span className="text-xs text-muted-foreground">{new Date(e.createdAt).toLocaleString()}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Section>
  )
}

function AgentTile() {
  const { data, isLoading, error } = useAgents()
  const published = data?.filter((a) => a.status === 'published').length ?? 0
  return <Tile to="/agents" label="Agents" loading={isLoading} error={error} value={data?.length}
    hint={data ? (data.length === 0 ? 'No agents yet' : `${published} published`) : undefined} />
}
function WorkflowTile() {
  const { data, isLoading, error } = useWorkflows()
  const active = data?.filter((w) => w.status === 'published').length ?? 0
  return <Tile to="/workflows" label="Active workflows" loading={isLoading} error={error} value={active}
    hint={data ? `${data.length} total` : undefined} />
}
function ApprovalTile() {
  const { data, isLoading, error } = useApprovals({ scope: 'inbox', status: 'pending', limit: 1 })
  return <Tile to="/approvals" label="Pending approvals" loading={isLoading} error={error} value={data?.total}
    hint={data ? (data.total === 0 ? 'Nothing waiting for you' : 'Waiting for your decision') : undefined} />
}
function AutomationTile() {
  const { data, isLoading, error } = useTriggers()
  const active = data?.filter((t) => t.state === 'active') ?? []
  const next = active.map((t) => t.nextRunAt).filter(Boolean).sort()[0]
  return <Tile to="/automation" label="Scheduled automations" loading={isLoading} error={error} value={active.length}
    hint={next ? `Next run ${new Date(next).toLocaleString()}` : data ? `${data.length} configured` : undefined} />
}
function KnowledgeTile() {
  const { data, isLoading, error } = useKnowledgeBases()
  const docs = data?.reduce((n, k) => n + k.documentCount, 0) ?? 0
  const bytes = data?.reduce((n, k) => n + k.storageBytes, 0) ?? 0
  return <Tile to="/knowledge" label="Knowledge bases" loading={isLoading} error={error} value={data?.length}
    hint={data ? `${docs} documents · ${formatBytes(bytes)}` : undefined} />
}

function UsageSection() {
  const { data, isLoading, error } = useUsageSummary()
  const monthly = data?.resources.filter((r) => r.kind === 'monthly' && r.limit !== null) ?? []
  const warnings = data ? sortWarnings(data.resources) : []
  return (
    <Section title="Monthly usage & remaining quota" to="/usage">
      {isLoading ? <Skeleton className="h-28 w-full" /> : error || !data ? (
        <p role="alert" className="text-sm text-destructive">Could not load usage.</p>
      ) : (
        <div className="space-y-2">
          {warnings.length > 0 && (
            <p role={warnings[0].level === 'exceeded' ? 'alert' : 'status'} className="rounded-md border border-amber-500/50 bg-amber-500/10 p-2 text-xs" data-testid="dash-quota-warning">
              {warnings.length} resource(s) near or at their limit — {resourceLabel(warnings[0].resource)}: {Math.round(warnings[0].percent ?? 0)}%.{' '}
              <Link className="underline" to="/usage">Details</Link>
            </p>
          )}
          <div className="grid gap-2 sm:grid-cols-2">
            {monthly.slice(0, 6).map((r) => (
              <div key={r.resource} className="rounded-lg border p-3">
                <div className="flex justify-between text-xs">
                  <span>{resourceLabel(r.resource)}</span>
                  <span className="text-muted-foreground">{formatQuantity(r.resource, r.remaining ?? 0)} left</span>
                </div>
                <div role="progressbar" aria-label={`${resourceLabel(r.resource)} usage`} aria-valuemin={0} aria-valuemax={100}
                  aria-valuenow={Math.round(Math.min(r.percent ?? 0, 100))} className="mt-1.5 h-1.5 overflow-hidden rounded bg-muted">
                  <div className={`h-full ${r.level === 'exceeded' ? 'bg-destructive' : r.level === 'ok' ? 'bg-primary' : 'bg-amber-500'}`}
                    style={{ width: `${Math.min(r.percent ?? 0, 100)}%` }} />
                </div>
                <p className="mt-1 text-[11px] text-muted-foreground">
                  {formatQuantity(r.resource, r.used + r.reserved)} of {formatLimit(r.resource, r.limit)}
                </p>
              </div>
            ))}
            {monthly.length === 0 && <p className="text-xs text-muted-foreground">Your plan has no monthly limits.</p>}
          </div>
        </div>
      )}
    </Section>
  )
}

function ActivitySection() {
  const { data, isLoading, error } = useAuditLogs({ limit: 8 }, true)
  return (
    <Section title="Recent workspace activity" to="/audit-logs">
      {isLoading ? <Skeleton className="h-24 w-full" /> : error ? (
        <p role="alert" className="text-sm text-destructive">Could not load activity.</p>
      ) : !data || data.items.length === 0 ? (
        <Card><CardContent className="p-6 text-center text-sm text-muted-foreground">No activity recorded yet.</CardContent></Card>
      ) : (
        <ul className="divide-y rounded-lg border text-xs">
          {data.items.map((a) => (
            <li key={a.id} className="flex items-center justify-between gap-2 p-2.5">
              <span className="font-mono">{a.action}</span>
              <span className="text-muted-foreground">{new Date(a.createdAt).toLocaleString()}</span>
            </li>
          ))}
        </ul>
      )}
    </Section>
  )
}

export function DashboardPage() {
  const { can, workspace, isLoading } = usePermissions()
  const [days, setDays] = useState('7')
  const n = Number(days)
  const anyTiles = can('agent:read') || can('workflow:read') || can('approval:read') || can('trigger:read') || can('knowledge:read')

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-4 md:p-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{workspace ? workspace.name : <Skeleton className="h-6 w-40" />}</h1>
          <p className="text-sm text-muted-foreground">Overview of your AI workforce{workspace ? ` · ${workspace.plan.name} plan` : ''}</p>
        </div>
        <div className="flex items-center gap-2">
          <label htmlFor="dash-range" className="text-xs text-muted-foreground">Period</label>
          <Select id="dash-range" className="h-8 w-auto" value={days} onChange={(e) => setDays(e.target.value)}>
            {RANGES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
          </Select>
        </div>
      </div>

      {isLoading && <Skeleton className="h-24 w-full" />}
      {!isLoading && !anyTiles && (
        <Card><CardContent className="p-6 text-sm text-muted-foreground">Your role does not include access to the workforce modules. Contact a workspace admin.</CardContent></Card>
      )}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {can('agent:read') && <AgentTile />}
        {can('workflow:read') && <WorkflowTile />}
        {can('approval:read') && <ApprovalTile />}
        {can('trigger:read') && <AutomationTile />}
        {can('knowledge:read') && <KnowledgeTile />}
        {can('workflow:read') && <ExecutionTiles days={n} />}
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        {can('workflow:read') && <RecentExecutions days={n} />}
        {can('usage:read') && <UsageSection />}
        {can('audit:read') && <ActivitySection />}
      </div>

      {can('agent:create') && can('workflow:create') && (
        <div className="flex flex-wrap gap-2">
          <Link to="/agents/new"><Button variant="outline">New agent</Button></Link>
          <Link to="/workflows?create=1"><Button variant="outline">New workflow</Button></Link>
        </div>
      )}
    </div>
  )
}
