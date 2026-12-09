import { Badge } from '@/components/ui/badge'
import { Card, CardContent } from '@/components/ui/card'
import { Select } from '@/components/ui/select'
import { UsageChart } from '@/components/workspace/UsageChart'
import { WorkspaceSwitcher } from '@/components/workspace/WorkspaceSwitcher'
import { Button } from '@/components/ui/button'
import {
  apiErrorMessage,
  useUsageEvents,
  useUsageSeries,
  useUsageSummary,
} from '@/features/workspace/api'
import {
  GROUPS,
  formatLimit,
  formatQuantity,
  levelTone,
  sortWarnings,
  warningText,
} from '@/features/workspace/helpers'
import { resourceLabel } from '@/lib/quota-events'
import type { ResourceUsage } from '@/types/workspace'
import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

function Meter({ r }: { r: ResourceUsage }) {
  const total = r.used + r.reserved
  const pct = r.percent === null ? 0 : Math.min(r.percent, 100)
  const bar = r.level === 'exceeded' ? 'bg-destructive' : r.level === 'ok' ? 'bg-primary' : 'bg-amber-500'
  return (
    <Card>
      <CardContent className="space-y-2 p-4">
        <div className="flex items-center justify-between gap-2">
          <p className="text-sm font-medium">{resourceLabel(r.resource)}</p>
          {r.level !== 'ok' && <Badge variant={levelTone(r.level)}>{r.level}</Badge>}
        </div>
        {r.limit === null ? (
          <p className="text-xs text-muted-foreground">
            {formatQuantity(r.resource, total)} used · Unlimited on this plan
          </p>
        ) : (
          <>
            <div
              role="progressbar"
              aria-label={`${resourceLabel(r.resource)} usage`}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(pct)}
              className="h-2 w-full overflow-hidden rounded bg-muted"
            >
              <div className={`h-full ${bar}`} style={{ width: `${pct}%` }} />
            </div>
            <p className="text-xs text-muted-foreground">
              {formatQuantity(r.resource, total)} of {formatLimit(r.resource, r.limit)} ({Math.round(r.percent ?? 0)}%)
              {' · '}
              {formatQuantity(r.resource, r.remaining ?? 0)} remaining
              {r.reserved > 0 && ` · ${formatQuantity(r.resource, r.reserved)} reserved by running/queued work`}
            </p>
          </>
        )}
      </CardContent>
    </Card>
  )
}

const TREND = [
  { value: 'workflow_executions', label: 'Workflow executions' },
  { value: 'agent_executions', label: 'Agent executions' },
  { value: 'llm_input_tokens,llm_output_tokens', label: 'LLM tokens' },
  { value: 'embedding_tokens', label: 'Embedding tokens' },
  { value: 'tool_calls', label: 'Tool calls' },
  { value: 'kb_documents_processed', label: 'Knowledge-base documents processed' },
]

export function UsagePage() {
  const { data, isLoading, error } = useUsageSummary()
  const [trend, setTrend] = useState(TREND[0].value)
  const [period, setPeriod] = useState<'day' | 'month'>('day')
  const [offset, setOffset] = useState(0)
  const series = useUsageSeries(period, period === 'day' ? 30 : 180, trend.split(','))
  const events = useUsageEvents(undefined, offset)

  if (isLoading) return <div className="p-8"><Loader2 className="h-5 w-5 animate-spin" /></div>
  if (error || !data)
    return <p role="alert" className="p-8 text-sm text-destructive">{apiErrorMessage(error)}</p>

  const warnings = sortWarnings(data.resources)
  const byKey = new Map(data.resources.map((r) => [r.resource, r]))
  const tokenSources = data.sources.llm_input_tokens ?? {}

  return (
    <div className="mx-auto max-w-5xl space-y-6 p-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Usage</h1>
          <p className="text-sm text-muted-foreground">
            {data.plan.name} plan · monthly allowances reset {new Date(data.periodEnd).toLocaleDateString()} (UTC)
            {data.plan.status !== 'active' && ` · subscription ${data.plan.status}`}
          </p>
        </div>
        <div className="flex items-center gap-3">
          <WorkspaceSwitcher />
          <Link to="/plans"><Button variant="outline">Plans</Button></Link>
        </div>
      </div>

      {warnings.length > 0 && (
        <div className="space-y-2" aria-label="Quota warnings">
          {warnings.map((r) => (
            <div
              key={r.resource}
              role={r.level === 'exceeded' ? 'alert' : 'status'}
              className={`rounded-md border p-3 text-sm ${r.level === 'exceeded' ? 'border-destructive/50 bg-destructive/10' : 'border-amber-500/50 bg-amber-500/10'}`}
            >
              {warningText(r)}{' '}
              <Link className="underline" to="/plans">Upgrade options</Link>
            </div>
          ))}
        </div>
      )}

      {GROUPS.map((g) => (
        <section key={g.title}>
          <h2 className="mb-2 text-sm font-semibold">{g.title}</h2>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {g.resources.map((k) => byKey.get(k)).filter((r): r is ResourceUsage => !!r).map((r) => (
              <Meter key={r.resource} r={r} />
            ))}
          </div>
        </section>
      ))}

      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold">Trends</h2>
          <div className="flex gap-2">
            <Select aria-label="Trend resource" className="h-8 w-auto" value={trend} onChange={(e) => setTrend(e.target.value)}>
              {TREND.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
            </Select>
            <Select aria-label="Trend period" className="h-8 w-auto" value={period} onChange={(e) => setPeriod(e.target.value as 'day' | 'month')}>
              <option value="day">Daily (30 days)</option>
              <option value="month">Monthly (6 months)</option>
            </Select>
          </div>
        </div>
        {series.isLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : (
          <UsageChart points={series.data?.points ?? []} label={`${period} trend`} />
        )}
      </section>

      <section className="grid gap-3 md:grid-cols-2">
        <Card>
          <CardContent className="space-y-1 p-4 text-sm">
            <h2 className="font-semibold">Token accounting</h2>
            <p className="text-xs text-muted-foreground">
              Provider-reported numbers come from the model provider. When a provider reports nothing, an
              estimate (≈ characters ÷ 4) is recorded and labelled.
            </p>
            {['provider', 'estimated'].map((src) => (
              <p key={src} className="text-xs">
                <Badge variant={src === 'provider' ? 'success' : 'warning'}>{src}</Badge>{' '}
                input {Math.round(tokenSources[src] ?? 0).toLocaleString()} · output{' '}
                {Math.round(data.sources.llm_output_tokens?.[src] ?? 0).toLocaleString()} · embeddings{' '}
                {Math.round(data.sources.embedding_tokens?.[src] ?? 0).toLocaleString()}
              </p>
            ))}
          </CardContent>
        </Card>
        <Card>
          <CardContent className="space-y-1 p-4 text-sm">
            <h2 className="font-semibold">Estimated AI cost this month</h2>
            {data.cost.pricingConfigured ? (
              <p data-testid="cost">
                ${data.cost.estimatedUsd.toFixed(4)} <Badge variant="outline">estimated</Badge>
              </p>
            ) : (
              <p data-testid="cost-unavailable" className="text-xs text-muted-foreground">
                Pricing is not configured on this server, so no cost is shown — cost is never guessed.
              </p>
            )}
            <p className="text-xs text-muted-foreground">Provider-reported cost: not available from current providers.</p>
          </CardContent>
        </Card>
      </section>

      <section className="space-y-2">
        <h2 className="text-sm font-semibold">Recent usage events</h2>
        {events.data && events.data.items.length === 0 ? (
          <p className="rounded border border-dashed p-6 text-center text-xs text-muted-foreground">No usage events yet.</p>
        ) : (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full text-xs">
              <thead className="bg-muted text-left">
                <tr><th className="p-2">When</th><th className="p-2">Resource</th><th className="p-2">Quantity</th><th className="p-2">Source</th></tr>
              </thead>
              <tbody>
                {events.data?.items.map((e) => (
                  <tr key={e.id} className="border-t">
                    <td className="p-2">{new Date(e.occurredAt).toLocaleString()}</td>
                    <td className="p-2 font-mono">{e.resourceType}</td>
                    <td className="p-2">{e.quantity.toLocaleString()} {e.unit}</td>
                    <td className="p-2"><Badge variant={e.source === 'provider' ? 'success' : e.source === 'estimated' ? 'warning' : 'outline'}>{e.source}</Badge></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="flex justify-end gap-2">
          <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 15))}>Previous</Button>
          <Button size="sm" variant="outline" disabled={offset + 15 >= (events.data?.total ?? 0)} onClick={() => setOffset(offset + 15)}>Next</Button>
        </div>
      </section>
    </div>
  )
}
