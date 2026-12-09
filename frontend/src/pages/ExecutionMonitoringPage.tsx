import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import {
  executionKeys,
  useExecutionHistory,
  useExecutionOverview,
} from '@/features/workflows/api'
import { getDevAccessToken } from '@/lib/api-client'
import { useQueryClient } from '@tanstack/react-query'
import { Activity, RefreshCcw } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

function statusVariant(status: string) {
  if (status === 'completed') return 'success'
  if (status === 'failed' || status === 'cancelled') return 'destructive'
  return 'secondary'
}

export function ExecutionMonitoringPage() {
  const queryClient = useQueryClient()
  const [searchParams] = useSearchParams()
  const [status, setStatus] = useState(searchParams.get('status') ?? '')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)

  const historyParams = useMemo(
    () => ({ page, pageSize: 20, status: status || undefined, q: q || undefined }),
    [page, q, status],
  )

  const { data: overview, isLoading: isOverviewLoading } = useExecutionOverview()
  const { data: history, isLoading: isHistoryLoading } = useExecutionHistory(historyParams)

  const successRate =
    overview && overview.total > 0 ? (overview.completed / overview.total) * 100 : 0

  useEffect(() => {
    const token = getDevAccessToken()
    if (!token) return
    const streamUrl = `/api/v1/executions/stream?access_token=${encodeURIComponent(token)}`
    const source = new EventSource(streamUrl)

    source.addEventListener('execution_event', () => {
      queryClient.invalidateQueries({ queryKey: executionKeys.overview(undefined, undefined) })
      queryClient.invalidateQueries({ queryKey: executionKeys.history(historyParams) })
    })

    source.onerror = () => {
      source.close()
    }

    return () => {
      source.close()
    }
  }, [historyParams, queryClient])

  const totalPages = history ? Math.max(1, Math.ceil(history.total / history.pageSize)) : 1

  return (
    <div className="mx-auto max-w-6xl p-8">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">Execution Monitoring</h1>
          <p className="text-sm text-muted-foreground">
            Observe workflow execution throughput, failures, retries, and live status.
          </p>
        </div>
        <Button variant="outline" onClick={() => {
          queryClient.invalidateQueries({ queryKey: executionKeys.overview(undefined, undefined) })
          queryClient.invalidateQueries({ queryKey: executionKeys.history(historyParams) })
        }}>
          <RefreshCcw className="h-4 w-4" />
          Refresh
        </Button>
      </div>

      <div className="mb-6 grid grid-cols-1 gap-4 md:grid-cols-3 lg:grid-cols-6">
        <Card>
          <CardHeader>
            <CardDescription>Total</CardDescription>
            <CardTitle>{overview?.total ?? 0}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader>
            <CardDescription>Running</CardDescription>
            <CardTitle>{overview?.running ?? 0}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader>
            <CardDescription>Failed</CardDescription>
            <CardTitle>{overview?.failed ?? 0}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader>
            <CardDescription>Success Rate</CardDescription>
            <CardTitle>{`${successRate.toFixed(1)}%`}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader>
            <CardDescription>Queued</CardDescription>
            <CardTitle>{overview?.queued ?? 0}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader>
            <CardDescription>Retrying</CardDescription>
            <CardTitle>{overview?.retrying ?? 0}</CardTitle>
          </CardHeader>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Execution History</CardTitle>
          <CardDescription>Filter and inspect recent runs.</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <Input
              value={q}
              onChange={(e) => {
                setPage(1)
                setQ(e.target.value)
              }}
              placeholder="Search execution id or error"
              className="w-72"
            />
            <Input
              value={status}
              onChange={(e) => {
                setPage(1)
                setStatus(e.target.value)
              }}
              placeholder="Status (queued, running, completed...)"
              className="w-72"
            />
          </div>

          {(isOverviewLoading || isHistoryLoading) && (
            <div className="rounded border p-8 text-center text-sm text-muted-foreground">
              Loading monitoring data...
            </div>
          )}

          {!isHistoryLoading && history && history.items.length === 0 && (
            <div className="rounded border border-dashed p-8 text-center text-sm text-muted-foreground">
              No executions found for the current filters.
            </div>
          )}

          {!isHistoryLoading && history && history.items.length > 0 && (
            <div className="space-y-2">
              {history.items.map((item) => (
                <div
                  key={item.id}
                  className="flex items-center justify-between rounded border p-3"
                >
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium">{item.id}</p>
                    <p className="text-xs text-muted-foreground">
                      Created {new Date(item.createdAt).toLocaleString()} · Retries {item.retryCount}
                    </p>
                  </div>
                  <div className="flex items-center gap-3">
                    <Badge variant={statusVariant(item.status)}>{item.status}</Badge>
                    <Link to={`/executions/${item.id}`}>
                      <Button size="sm" variant="outline">
                        <Activity className="h-4 w-4" />
                        View Timeline
                      </Button>
                    </Link>
                  </div>
                </div>
              ))}
            </div>
          )}

          <div className="mt-4 flex items-center justify-between text-sm">
            <span className="text-muted-foreground">
              Page {history?.page ?? page} of {totalPages}
            </span>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Previous
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => p + 1)}
              >
                Next
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
