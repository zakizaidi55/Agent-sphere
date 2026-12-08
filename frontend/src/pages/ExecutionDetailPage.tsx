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
    <div className="mx-auto max-w-5xl p-8">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">Execution Timeline</h1>
          <p className="text-sm text-muted-foreground">Execution {execution.id}</p>
        </div>
        <div className="flex items-center gap-2">
          <Link to="/executions">
            <Button variant="outline" size="sm">Back to Monitoring</Button>
          </Link>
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
              <span>{execution.workflowName} (v{execution.workflowVersionNumber})</span>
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
