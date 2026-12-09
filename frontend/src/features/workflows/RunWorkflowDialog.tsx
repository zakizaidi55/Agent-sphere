import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Textarea } from '@/components/ui/textarea'
import {
  useCancelExecution,
  useExecuteWorkflow,
  useExecution,
  useRetryExecution,
} from '@/features/workflows/api'
import { useWorkflowEditorStore } from '@/features/workflows/editor-store'
import { useRunHighlightStore } from '@/features/workflows/run-highlight-store'
import { cn } from '@/lib/utils'
import type { NodeExecutionStatus } from '@/types/execution'
import { Link } from 'react-router-dom'
import { Loader2, Play, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

interface RunWorkflowDialogProps {
  workflowId: string
  open: boolean
  onOpenChange: (open: boolean) => void
}

const NODE_STATUS_VARIANT: Record<
  NodeExecutionStatus,
  'default' | 'secondary' | 'destructive' | 'success' | 'warning'
> = {
  pending: 'secondary',
  running: 'warning',
  completed: 'success',
  failed: 'destructive',
  skipped: 'secondary',
  waiting: 'warning',
}

export function RunWorkflowDialog({
  workflowId,
  open,
  onOpenChange,
}: RunWorkflowDialogProps) {
  const [inputJson, setInputJson] = useState('{}')
  const [parseError, setParseError] = useState<string | null>(null)
  const [executionId, setExecutionId] = useState<string | null>(null)

  const {
    mutate: execute,
    isPending: isExecuting,
    error: executeError,
  } = useExecuteWorkflow({
    onSuccess: (data) => setExecutionId(data.id),
  })

  const { data: execution, isFetching: isLoadingDetail } = useExecution(
    executionId ?? undefined,
  )
  const { mutate: cancelExecution, isPending: isCancelling } = useCancelExecution()
  const { mutate: retryExecution, isPending: isRetrying } = useRetryExecution({
    onSuccess: (data) => {
      clearHighlights()
      setExecutionId(data.id)
    },
  })

  const edges = useWorkflowEditorStore((s) => s.edges)
  const runHighlights = useRunHighlightStore((s) => s.nodeStatuses)
  const setNodeStatus = useRunHighlightStore((s) => s.setNodeStatus)
  const setActiveEdges = useRunHighlightStore((s) => s.setActiveEdges)
  const clearHighlights = useRunHighlightStore((s) => s.clear)
  const timersRef = useRef<ReturnType<typeof setTimeout>[]>([])

  // Stage the per-node highlight reveal across the canvas so the run
  // visibly "moves" through the graph, even though the backend already
  // ran everything synchronously by the time we get the full result back.
  useEffect(() => {
    timersRef.current.forEach(clearTimeout)
    timersRef.current = []
    if (!execution) return

    const STEP_MS = 650
    let previousNodeId: string | null = null

    execution.nodeExecutions.forEach((node, index) => {
      const incomingEdge = previousNodeId
        ? edges.find(
            (e) => e.source === previousNodeId && e.target === node.nodeId,
          )
        : undefined
      const startAt = index * STEP_MS

      if (node.status === 'skipped') {
        timersRef.current.push(
          setTimeout(() => setNodeStatus(node.nodeId, 'skipped'), startAt),
        )
      } else {
        timersRef.current.push(
          setTimeout(() => {
            if (incomingEdge) setActiveEdges([incomingEdge.id])
            setNodeStatus(node.nodeId, 'running')
          }, startAt),
        )
        timersRef.current.push(
          setTimeout(
            () => setNodeStatus(node.nodeId, node.status),
            startAt + STEP_MS * 0.7,
          ),
        )
      }
      previousNodeId = node.nodeId
    })

    return () => {
      timersRef.current.forEach(clearTimeout)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [execution])

  const handleRun = () => {
    setParseError(null)
    let parsed: Record<string, unknown>
    try {
      parsed = inputJson.trim() ? JSON.parse(inputJson) : {}
    } catch {
      setParseError('Input must be valid JSON (e.g. {} or {"topic": "AI"})')
      return
    }
    clearHighlights()
    execute({ workflowId, inputData: parsed })
  }

  const handleRunAgain = () => {
    clearHighlights()
    setExecutionId(null)
  }

  const handleClose = (nextOpen: boolean) => {
    if (!nextOpen) {
      setExecutionId(null)
      setParseError(null)
      clearHighlights()
    }
    onOpenChange(nextOpen)
  }

  if (!open) return null

  if (!executionId) {
    return (
      <Dialog open={open} onOpenChange={handleClose}>
        <DialogHeader>
          <DialogTitle>Run workflow</DialogTitle>
          <DialogDescription>
            The workflow must be published before it can run. Provide
            optional JSON input data below. Execution is asynchronous and
            returns an execution ID immediately.
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-3">
          <div className="flex flex-col gap-1.5">
            <Label className="text-xs text-muted-foreground">
              Input data (JSON)
            </Label>
            <Textarea
              rows={5}
              value={inputJson}
              onChange={(e) => setInputJson(e.target.value)}
              className="font-mono text-xs"
            />
            {parseError && (
              <p className="text-xs text-destructive">{parseError}</p>
            )}
          </div>
          {executeError && (
            <p className="text-xs text-destructive">{executeError.message}</p>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => handleClose(false)}>
            Cancel
          </Button>
          <Button onClick={handleRun} disabled={isExecuting}>
            {isExecuting ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Play className="h-4 w-4" />
            )}
            Run
          </Button>
        </DialogFooter>
      </Dialog>
    )
  }

  // Execution is in flight / finished: render a small, non-blocking
  // floating panel instead of a modal, so the canvas (and the node/edge
  // highlight animation) stays fully visible and interactive.
  const isRunning = execution
    ? execution.status === 'queued' ||
      execution.status === 'running' ||
      execution.status === 'retrying' ||
      execution.status === 'waiting_approval'
    : true

  return (
    <div className="fixed bottom-4 right-4 z-40 flex w-96 flex-col gap-3 rounded-lg border bg-background p-4 shadow-lg">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold">Run workflow</h3>
        <Button
          size="icon"
          variant="ghost"
          className="h-6 w-6"
          onClick={() => handleClose(false)}
          aria-label="Close"
        >
          <X className="h-3.5 w-3.5" />
        </Button>
      </div>

      {isLoadingDetail && !execution ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Starting…
        </div>
      ) : execution ? (
        <>
          <div className="flex items-center gap-2">
            <span className="text-sm font-medium">Status:</span>
            <Badge
              variant={
                execution.status === 'completed'
                  ? 'success'
                  : execution.status === 'failed'
                    ? 'destructive'
                    : execution.status === 'cancelled'
                      ? 'secondary'
                    : 'secondary'
              }
            >
              {isRunning && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
              {execution.status}
            </Badge>
          </div>

          {execution.status === 'waiting_approval' && (
            <p className="rounded-md border border-pink-300 bg-pink-50 p-2 text-xs text-pink-900">
              Paused: waiting for a human approval.{' '}
              <Link to="/approvals" className="underline">
                Open the approval inbox
              </Link>
            </p>
          )}

          <div className="text-xs text-muted-foreground">
            Execution ID: <span className="font-mono">{execution.id}</span>
          </div>

          {execution.errorMessage && (
            <p className="rounded-md bg-destructive/10 p-2 text-xs text-destructive">
              {execution.errorMessage}
            </p>
          )}

          {execution.outputData && (
            <div className="flex flex-col gap-1.5">
              <Label className="text-xs text-muted-foreground">Output</Label>
              <pre className="max-h-32 overflow-auto rounded-md bg-muted p-2 text-xs">
                {JSON.stringify(execution.outputData, null, 2)}
              </pre>
            </div>
          )}

          <div className="flex flex-col gap-1.5">
            <Label className="text-xs text-muted-foreground">Nodes</Label>
            <ScrollArea className="max-h-40">
              <div className="flex flex-col gap-1.5">
                {execution.nodeExecutions.map((node) => (
                  <div
                    key={node.id}
                    className={cn(
                      'flex items-center justify-between rounded-md border px-2 py-1.5 text-xs transition-colors',
                      runHighlights[node.nodeId] === 'running' &&
                        'border-amber-400 bg-amber-50 dark:bg-amber-950/30',
                    )}
                  >
                    <span className="font-mono">{node.nodeId}</span>
                    <Badge variant={NODE_STATUS_VARIANT[runHighlights[node.nodeId] ?? node.status]}>
                      {runHighlights[node.nodeId] ?? node.status}
                    </Badge>
                  </div>
                ))}
              </div>
            </ScrollArea>
          </div>
        </>
      ) : null}

      <div className="flex justify-end gap-2">
        {execution && isRunning && (
          <Button
            variant="outline"
            size="sm"
            onClick={() => cancelExecution(execution.id)}
            disabled={isCancelling}
          >
            {isCancelling ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
            Cancel
          </Button>
        )}
        {execution && (execution.status === 'failed' || execution.status === 'cancelled') && (
          <Button
            variant="outline"
            size="sm"
            onClick={() => retryExecution(execution.id)}
            disabled={isRetrying}
          >
            {isRetrying ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
            Retry
          </Button>
        )}
        <Button variant="outline" size="sm" onClick={handleRunAgain}>
          Run again
        </Button>
        <Button size="sm" onClick={() => handleClose(false)}>
          Close
        </Button>
      </div>
    </div>
  )
}
