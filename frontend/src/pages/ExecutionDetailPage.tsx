import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  executionKeys,
  useCancelExecution,
  useExecution,
  useExecutionEvents,
  useRetryExecution,
} from '@/features/workflows/api'
import { getDevAccessToken } from '@/lib/api-client'
import type { ExecutionEventRead } from '@/types/execution'
import { useQueryClient } from '@tanstack/react-query'
import { usePermissions } from '@/app/usePermissions'
import { JsonInspector } from '@/features/workflows/JsonInspector'
import { apiClient } from '@/lib/api-client'
import { useQuery } from '@tanstack/react-query'
import { Loader2, RotateCcw, Square } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

function statusVariant(status: string) {
  if (status === 'completed') return 'success'
  if (status === 'failed' || status === 'cancelled') return 'destructive'
  return 'secondary'
}

export function ExecutionDetailPage() {
  const { executionId } = useParams<{ executionId: string }>()
  const { can } = usePermissions()
  const toolRuns = useQuery({
    queryKey: ['tool-executions', 'run', executionId],
    enabled: !!executionId && can('tool:read'),
    queryFn: async () => (await apiClient.get<{ items: { id: string; toolKey: string; status: string; agentId: string | null; durationMs: number | null; approvalId: string | null }[] }>('/tool-executions', { params: { workflowExecutionId: executionId, limit: 50 } })).data.items,
  })
  const queryClient = useQueryClient()
  const [liveEvents, setLiveEvents] = useState<ExecutionEventRead[]>([])

  const { data: execution, isLoading: isExecutionLoading } = useExecution(executionId)
  const { data: persistedEvents, isLoading: isEventsLoading } = useExecutionEvents(executionId)

  const { mutate: cancelExecution, isPending: isCancelling } = useCancelExecution({
    onSuccess: () => {
      if (!executionId) return
      queryClient.invalidateQueries({ queryKey: executionKeys.detail(executionId) })
      queryClient.invalidateQueries({ queryKey: executionKeys.events(executionId, 0) })
    },
  })

  const { mutate: retryExecution, isPending: isRetrying } = useRetryExecution({
    onSuccess: () => {
      if (!executionId) return
      queryClient.invalidateQueries({ queryKey: executionKeys.detail(executionId) })
      queryClient.invalidateQueries({ queryKey: executionKeys.events(executionId, 0) })
    },
  })

  const mergedEvents = useMemo(() => {
    const byId = new Map<number, ExecutionEventRead>()
    for (const event of persistedEvents ?? []) byId.set(event.id, event)
    for (const event of liveEvents) byId.set(event.id, event)
    return [...byId.values()].sort((a, b) => a.id - b.id)
  }, [liveEvents, persistedEvents])

  useEffect(() => {
    if (!executionId) return
    const token = getDevAccessToken()
    if (!token) return

    const lastId = mergedEvents.length > 0 ? mergedEvents[mergedEvents.length - 1].id : undefined
    const query = new URLSearchParams({
      execution_id: executionId,
      access_token: token,
    })
    if (lastId != null) query.set('after_event_id', String(lastId))

    const source = new EventSource(`/api/v1/executions/stream?${query.toString()}`)
    source.addEventListener('execution_event', (evt) => {
      try {
        const payload = JSON.parse((evt as MessageEvent).data) as ExecutionEventRead
        setLiveEvents((prev) => {
          if (prev.some((row) => row.id === payload.id)) return prev
          return [...prev, payload]
        })
      } catch {
      }
      queryClient.invalidateQueries({ queryKey: executionKeys.detail(executionId) })
    })

    source.onerror = () => {
      source.close()
    }

    return () => {
      source.close()
    }
  }, [executionId, mergedEvents, queryClient])

  if (!executionId) return null

  if (isExecutionLoading) {
    return (
      <div className="mx-auto max-w-5xl p-8 text-sm text-muted-foreground">
        Loading execution...
      </div>
    )
  }

  if (!execution) {
    return (
      <div className="mx-auto max-w-5xl p-8 text-sm text-muted-foreground">
        Execution not found.
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-5xl p-4 md:p-8">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">Execution Timeline</h1>
          <p className="text-sm text-muted-foreground">Execution {execution.id}</p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => cancelExecution(executionId)}
            disabled={isCancelling || execution.status === 'completed' || execution.status === 'failed' || execution.status === 'cancelled'}
          >
            {isCancelling ? <Loader2 className="h-4 w-4 animate-spin" /> : <Square className="h-4 w-4" />}
            Cancel
          </Button>
          <Button
            size="sm"
            onClick={() => retryExecution(executionId)}
            disabled={isRetrying || (execution.status !== 'failed' && execution.status !== 'cancelled')}
          >
            {isRetrying ? <Loader2 className="h-4 w-4 animate-spin" /> : <RotateCcw className="h-4 w-4" />}
            Retry
          </Button>
        </div>
      </div>

      <div className="mb-6 grid grid-cols-1 gap-4 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Execution Summary</CardTitle>
            <CardDescription>Current status and metadata.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Status</span>
              <Badge variant={statusVariant(execution.status)}>{execution.status}</Badge>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Workflow</span>
              <Link className="underline" to={`/workflows/${execution.workflowId}`}>
                {execution.workflowName} (v{execution.workflowVersionNumber})
              </Link>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Retry Count</span>
              <span>{execution.retryCount} / {execution.maxRetries}</span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Current Node</span>
              <span>{execution.currentNodeId ?? '-'}</span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Duration</span>
              <span data-testid="duration">
                {execution.startedAt && execution.completedAt
                  ? `${Math.max(0, Math.round((Date.parse(execution.completedAt) - Date.parse(execution.startedAt)) / 100) / 10)} s`
                  : execution.startedAt ? 'running…' : '-'}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Tokens (in / out)</span>
              <span data-testid="tokens">
                {execution.tokenUsage && (execution.tokenUsage.input_tokens != null || execution.tokenUsage.output_tokens != null)
                  ? `${String(execution.tokenUsage.input_tokens ?? 0)} / ${String(execution.tokenUsage.output_tokens ?? 0)}`
                  : 'not reported'}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">Estimated Cost (USD)</span>
              <span>{execution.estimatedCostUsd != null ? execution.estimatedCostUsd.toFixed(6) : '-'}</span>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Node Results</CardTitle>
            <CardDescription>Latest status per node execution.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {execution.nodeExecutions.length === 0 && (
              <div className="text-sm text-muted-foreground">No node execution rows yet.</div>
            )}
            {execution.nodeExecutions.map((node) => (
              <div key={node.id} className="flex items-center justify-between rounded border p-2 text-sm">
                <div>
                  <p className="font-medium">{node.nodeId}</p>
                  <p className="text-xs text-muted-foreground">{node.nodeType}</p>
                </div>
                <div className="text-right">
                  <Badge variant={statusVariant(node.status)}>{node.status}</Badge>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {node.durationMs != null ? `${node.durationMs} ms` : '-'}
                  </p>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      {execution.errorMessage && (
        <div role="alert" data-testid="execution-error" className="mb-6 rounded-md border border-destructive/40 bg-red-50 p-3 text-sm text-red-950">
          <p className="font-medium">Error</p>
          <p>{execution.errorMessage}</p>
          {execution.deadLetteredAt && <p className="mt-1 text-xs">Dead-lettered: retries are exhausted or unsafe.</p>}
        </div>
      )}
      {execution.status === 'waiting_approval' && (
        <div role="status" className="mb-6 rounded-md border border-amber-500/50 bg-amber-500/10 p-3 text-sm">
          This run is paused for a human decision. <Link className="underline" to="/approvals">Open the approval inbox</Link>.
        </div>
      )}

      <div className="mb-6 grid gap-3 md:grid-cols-2">
        <JsonInspector title="Run input" value={execution.inputData} allowed={can('workflow:execute')} testId="run-input" />
        <JsonInspector title="Run output" value={execution.outputData} allowed={can('workflow:execute')} testId="run-output" />
        {execution.nodeExecutions.map((n) => (
          <JsonInspector key={n.id} title={`Node ${n.nodeId}: ${n.status}${n.errorMessage ? ' (error)' : ''}`}
            value={{ input: n.inputData, output: n.outputData, error: n.errorMessage }} allowed={can('workflow:execute')} />
        ))}
      </div>

      {can('tool:read') && (toolRuns.data?.length ?? 0) > 0 && (
        <Card className="mb-6">
          <CardHeader>
            <CardTitle>Tool calls and related agents</CardTitle>
            <CardDescription>Tools executed by agents during this run.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-1 text-sm">
            {toolRuns.data!.map((t) => (
              <div key={t.id} className="flex flex-wrap items-center justify-between gap-2 rounded border p-2">
                <span className="font-mono text-xs">{t.toolKey}</span>
                <Badge variant={statusVariant(t.status === 'succeeded' ? 'completed' : t.status === 'failed' || t.status === 'denied' ? 'failed' : 'running')}>{t.status.replace('_', ' ')}</Badge>
                <span className="text-xs text-muted-foreground">{t.durationMs != null ? `${t.durationMs} ms` : ''}</span>
                <span className="space-x-2 text-xs">
                  {t.agentId && <Link className="underline" to={`/agents/${t.agentId}`}>agent</Link>}
                  {t.approvalId && <Link className="underline" to={`/approvals/${t.approvalId}`}>approval</Link>}
                </span>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Event Timeline</CardTitle>
          <CardDescription>Persisted and live execution events (SSE).</CardDescription>
        </CardHeader>
        <CardContent>
          {isEventsLoading && mergedEvents.length === 0 && (
            <div className="text-sm text-muted-foreground">Loading events...</div>
          )}
          {mergedEvents.length === 0 && !isEventsLoading && (
            <div className="text-sm text-muted-foreground">No events yet.</div>
          )}
          <div className="space-y-2">
            {mergedEvents.map((event) => (
              <div key={event.id} className="rounded border p-3">
                <div className="mb-1 flex items-center justify-between">
                  <p className="text-sm font-medium">{event.eventType}</p>
                  <span className="text-xs text-muted-foreground">
                    #{event.id} · {new Date(event.createdAt).toLocaleTimeString()}
                  </span>
                </div>
                <div className="flex items-center gap-2 text-xs text-muted-foreground">
                  {event.status && <Badge variant={statusVariant(event.status)}>{event.status}</Badge>}
                  {event.nodeId && <span>node: {event.nodeId}</span>}
                  {event.retryCount != null && <span>retry: {event.retryCount}</span>}
                </div>
                {event.message && <p className="mt-2 text-sm">{event.message}</p>}
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
