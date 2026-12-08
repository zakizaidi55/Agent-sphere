import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  Dialog,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { ConfigPanel } from '@/features/workflows/ConfigPanel'
import { NodeSidebar } from '@/features/workflows/NodeSidebar'
import { RunWorkflowDialog } from '@/features/workflows/RunWorkflowDialog'
import { WorkflowCanvas } from '@/features/workflows/WorkflowCanvas'
import {
  usePublishWorkflow,
  useRestoreWorkflowVersion,
  useWorkflow,
  useWorkflowVersions,
} from '@/features/workflows/api'
import { useWorkflowEditorStore } from '@/features/workflows/editor-store'
import { useRunHighlightStore } from '@/features/workflows/run-highlight-store'
import { useAutosave } from '@/features/workflows/useAutosave'
import { ReactFlowProvider } from '@xyflow/react'
import {
  ArrowLeft,
  Copy,
  History,
  Loader2,
  Play,
  Redo2,
  UploadCloud,
  Undo2,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

function AutosaveIndicator({ workflowId }: { workflowId: string }) {
  const { status, saveNow } = useAutosave(workflowId)
  const label =
    status === 'saving'
      ? 'Saving…'
      : status === 'saved'
        ? 'All changes saved'
        : status === 'error'
          ? 'Save failed'
          : 'Unsaved'

  return (
    <div className="flex items-center gap-2">
      <Badge variant={status === 'error' ? 'destructive' : 'secondary'}>
        {status === 'saving' && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
        {label}
      </Badge>
      <Button size="sm" variant="outline" onClick={saveNow}>
        Save
      </Button>
    </div>
  )
}

function EditorToolbar({
  workflowId,
  workflowStatus,
  draftVersion,
}: {
  workflowId: string
  workflowStatus: string
  draftVersion: number
}) {
  const name = useWorkflowEditorStore((s) => s.name)
  const setName = useWorkflowEditorStore((s) => s.setName)
  const selectedNodeId = useWorkflowEditorStore((s) => s.selectedNodeId)
  const duplicateNode = useWorkflowEditorStore((s) => s.duplicateNode)
  const undo = useWorkflowEditorStore((s) => s.undo)
  const redo = useWorkflowEditorStore((s) => s.redo)
  const canUndo = useWorkflowEditorStore((s) => s.past.length > 0)
  const canRedo = useWorkflowEditorStore((s) => s.future.length > 0)
  const [runDialogOpen, setRunDialogOpen] = useState(false)
  const [versionsOpen, setVersionsOpen] = useState(false)
  const [publishError, setPublishError] = useState<string | null>(null)

  const { mutate: publish, isPending: isPublishing } = usePublishWorkflow({
    onSuccess: () => setPublishError(null),
    onError: (error) => setPublishError(error.message),
  })

  const { data: versions, isLoading: isVersionsLoading } = useWorkflowVersions(workflowId)
  const { mutate: restoreVersion, isPending: isRestoring } = useRestoreWorkflowVersion({
    onSuccess: () => setVersionsOpen(false),
  })

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-4 border-b bg-background px-4">
      <div className="flex items-center gap-3">
        <Link to="/workflows">
          <Button size="icon" variant="ghost" aria-label="Back to workflows">
            <ArrowLeft className="h-4 w-4" />
          </Button>
        </Link>
        <Input
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="h-8 w-64 border-none px-1 text-sm font-semibold shadow-none focus-visible:ring-1"
        />
        <Badge variant={workflowStatus === 'published' ? 'success' : 'secondary'}>
          {workflowStatus}
        </Badge>
        {publishError && (
          <span className="max-w-md truncate text-xs text-destructive" title={publishError}>
            {publishError}
          </span>
        )}
      </div>
      <div className="flex items-center gap-2">
        <Button
          size="icon"
          variant="ghost"
          aria-label="Undo"
          title="Undo (Ctrl/Cmd+Z)"
          onClick={undo}
          disabled={!canUndo}
        >
          <Undo2 className="h-4 w-4" />
        </Button>
        <Button
          size="icon"
          variant="ghost"
          aria-label="Redo"
          title="Redo (Ctrl/Cmd+Shift+Z)"
          onClick={redo}
          disabled={!canRedo}
        >
          <Redo2 className="h-4 w-4" />
        </Button>
        <Button
          size="icon"
          variant="ghost"
          aria-label="Duplicate selected node"
          title="Duplicate selected node (Ctrl/Cmd+D)"
          onClick={() => selectedNodeId && duplicateNode(selectedNodeId)}
          disabled={!selectedNodeId}
        >
          <Copy className="h-4 w-4" />
        </Button>
        <Button
          size="sm"
          variant="outline"
          onClick={() => setVersionsOpen(true)}
          aria-label="Workflow versions"
        >
          <History className="h-4 w-4" />
          Versions
        </Button>
        <AutosaveIndicator workflowId={workflowId} />
        <Button
          size="sm"
          variant="outline"
          onClick={() => publish(workflowId)}
          disabled={isPublishing}
        >
          {isPublishing ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <UploadCloud className="h-4 w-4" />
          )}
          Publish
        </Button>
        <Button size="sm" onClick={() => setRunDialogOpen(true)}>
          <Play className="h-4 w-4" />
          Run
        </Button>
      </div>
      <RunWorkflowDialog
        workflowId={workflowId}
        open={runDialogOpen}
        onOpenChange={setRunDialogOpen}
      />
      <Dialog open={versionsOpen} onOpenChange={setVersionsOpen}>
        <DialogHeader>
          <DialogTitle>Workflow versions</DialogTitle>
          <DialogDescription>
            Restore any previous version into the current draft.
          </DialogDescription>
        </DialogHeader>
        <ScrollArea className="max-h-80 pr-1">
          <div className="space-y-2">
            {isVersionsLoading && (
              <div className="flex items-center justify-center py-4 text-sm text-muted-foreground">
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                Loading versions…
              </div>
            )}
            {!isVersionsLoading && versions?.length === 0 && (
              <div className="rounded border border-dashed p-4 text-sm text-muted-foreground">
                No versions available.
              </div>
            )}
            {versions?.map((version) => {
              const isCurrentDraft = version.version === draftVersion && version.status === 'draft'
              return (
                <div
                  key={version.id}
                  className="flex items-center justify-between rounded border p-3"
                >
                  <div>
                    <p className="text-sm font-medium">Version {version.version}</p>
                    <p className="text-xs text-muted-foreground">
                      {version.status}
                      {version.publishedAt
                        ? ` · Published ${new Date(version.publishedAt).toLocaleString()}`
                        : ` · Created ${new Date(version.createdAt).toLocaleString()}`}
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={isCurrentDraft || isRestoring}
                    onClick={() =>
                      restoreVersion({
                        workflowId,
                        versionNumber: version.version,
                      })
                    }
                  >
                    Restore
                  </Button>
                </div>
              )
            })}
          </div>
        </ScrollArea>
        <DialogFooter>
          <Button variant="outline" onClick={() => setVersionsOpen(false)}>
            Close
          </Button>
        </DialogFooter>
      </Dialog>
    </header>
  )
}

export function WorkflowEditorPage() {
  const { workflowId } = useParams<{ workflowId: string }>()
  const { data, isLoading, isError } = useWorkflow(workflowId)
  const loadDefinition = useWorkflowEditorStore((s) => s.loadDefinition)
  const reset = useWorkflowEditorStore((s) => s.reset)

  useEffect(() => {
    if (data) {
      loadDefinition(
        data.id,
        data.name,
        data.description ?? '',
        data.draft.definition,
      )
    }
    return () => {
      reset()
      useRunHighlightStore.getState().clear()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data])

  if (!workflowId) return null

  if (isLoading) {
    return (
      <div className="flex h-screen w-screen items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    )
  }

  if (isError || !data) {
    return (
      <div className="flex h-screen w-screen items-center justify-center text-sm text-muted-foreground">
        Workflow not found.
      </div>
    )
  }

  return (
    <div className="flex h-screen w-screen flex-col">
      <EditorToolbar
        workflowId={workflowId}
        workflowStatus={data.status}
        draftVersion={data.draft.version}
      />
      <div className="flex min-h-0 flex-1">
        <NodeSidebar />
        <div className="min-w-0 flex-1">
          <ReactFlowProvider>
            <WorkflowCanvas />
          </ReactFlowProvider>
        </div>
        <ConfigPanel />
      </div>
    </div>
  )
}
