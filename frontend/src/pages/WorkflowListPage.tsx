import { usePermissions } from '@/app/usePermissions'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import {
  useArchiveWorkflow,
  useCreateWorkflow,
  useDeleteWorkflow,
  useDuplicateWorkflow,
  useRenameWorkflow,
  useUnarchiveWorkflow,
  useWorkflows,
} from '@/features/workflows/api'
import type { WorkflowSummary } from '@/types/workflow'
import { Archive, ArchiveRestore, Copy, Loader2, Pencil, Plus, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

type Filter = 'active' | 'draft' | 'published' | 'archived' | 'all'

export function WorkflowListPage() {
  const { data: workflows, isLoading, error } = useWorkflows()
  const { can } = usePermissions()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const [dialogOpen, setDialogOpen] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [q, setQ] = useState('')
  const [filter, setFilter] = useState<Filter>('active')
  const [renaming, setRenaming] = useState<WorkflowSummary | null>(null)
  const [deleting, setDeleting] = useState<WorkflowSummary | null>(null)

  // sidebar "Workflow Builder" deep link: /workflows?create=1
  useEffect(() => {
    if (params.get('create') === '1') {
      setDialogOpen(true)
      params.delete('create')
      setParams(params, { replace: true })
    }
  }, [params, setParams])

  const { mutate: create, isPending } = useCreateWorkflow({
    onSuccess: (workflow) => {
      setDialogOpen(false)
      setName('')
      setDescription('')
      navigate(`/workflows/${workflow.id}`)
    },
  })
  const rename = useRenameWorkflow()
  const duplicate = useDuplicateWorkflow()
  const archive = useArchiveWorkflow()
  const unarchive = useUnarchiveWorkflow()
  const del = useDeleteWorkflow()

  const visible = useMemo(() => {
    const needle = q.trim().toLowerCase()
    return (workflows ?? []).filter((w) => {
      if (filter === 'active' && w.status === 'archived') return false
      if ((filter === 'draft' || filter === 'published' || filter === 'archived') && w.status !== filter) return false
      return !needle || w.name.toLowerCase().includes(needle) || (w.description ?? '').toLowerCase().includes(needle)
    })
  }, [workflows, q, filter])

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-4 md:p-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Workflows</h1>
          <p className="text-sm text-muted-foreground">Build and manage visual agent workflows</p>
        </div>
        {can('workflow:create') && (
          <Button onClick={() => setDialogOpen(true)}>
            <Plus className="h-4 w-4" />
            New workflow
          </Button>
        )}
      </div>

      <div className="flex flex-wrap gap-2">
        <Input aria-label="Search workflows" className="max-w-xs" placeholder="Search by name or description…" value={q} onChange={(e) => setQ(e.target.value)} />
        <Select aria-label="Filter workflows" className="w-auto" value={filter} onChange={(e) => setFilter(e.target.value as Filter)}>
          <option value="active">Active (not archived)</option>
          <option value="all">All</option>
          <option value="draft">Draft</option>
          <option value="published">Published</option>
          <option value="archived">Archived</option>
        </Select>
      </div>

      {isLoading && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true">
          {[0, 1, 2].map((i) => <Skeleton key={i} className="h-36" />)}
        </div>
      )}
      {error && <p role="alert" className="text-sm text-destructive">{(error as Error).message}</p>}

      {!isLoading && !error && workflows?.length === 0 && (
        <div className="rounded-lg border border-dashed p-16 text-center text-sm text-muted-foreground" data-testid="workflows-empty">
          No workflows yet. Create your first one to get started.
        </div>
      )}
      {!isLoading && workflows && workflows.length > 0 && visible.length === 0 && (
        <p className="rounded-lg border border-dashed p-10 text-center text-sm text-muted-foreground">No workflows match your filters.</p>
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {visible.map((workflow) => (
          <Card key={workflow.id} className="transition-shadow hover:shadow-md" data-testid={`workflow-${workflow.name}`}>
            <CardHeader className="cursor-pointer" onClick={() => navigate(`/workflows/${workflow.id}`)}>
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="truncate">{workflow.name}</CardTitle>
                <Badge variant={workflow.status === 'published' ? 'success' : workflow.status === 'archived' ? 'outline' : 'secondary'}>
                  {workflow.status}
                </Badge>
              </div>
              <CardDescription>{workflow.description || 'No description'}</CardDescription>
            </CardHeader>
            <CardContent className="text-xs text-muted-foreground">
              Draft v{workflow.latestVersion}
              {workflow.publishedVersion ? ` · Published v${workflow.publishedVersion}` : ''}
            </CardContent>
            <CardFooter className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
              <span>Updated {new Date(workflow.updatedAt).toLocaleString()}</span>
              <span className="flex gap-1">
                {can('workflow:update') && (
                  <>
                    <Button size="icon" variant="ghost" aria-label={`Rename ${workflow.name}`} onClick={() => setRenaming(workflow)}><Pencil className="h-3.5 w-3.5" /></Button>
                    {can('workflow:create') && (
                      <Button size="icon" variant="ghost" aria-label={`Duplicate ${workflow.name}`} disabled={duplicate.isPending} onClick={() => duplicate.mutate(workflow.id)}><Copy className="h-3.5 w-3.5" /></Button>
                    )}
                    {workflow.status === 'archived' ? (
                      <Button size="icon" variant="ghost" aria-label={`Restore ${workflow.name}`} onClick={() => unarchive.mutate(workflow.id)}><ArchiveRestore className="h-3.5 w-3.5" /></Button>
                    ) : (
                      <Button size="icon" variant="ghost" aria-label={`Archive ${workflow.name}`} onClick={() => archive.mutate(workflow.id)}><Archive className="h-3.5 w-3.5" /></Button>
                    )}
                  </>
                )}
                {can('workflow:delete') && (
                  <Button size="icon" variant="ghost" aria-label={`Delete ${workflow.name}`} onClick={() => setDeleting(workflow)}><Trash2 className="h-3.5 w-3.5 text-destructive" /></Button>
                )}
              </span>
            </CardFooter>
          </Card>
        ))}
      </div>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogHeader>
          <DialogTitle>Create workflow</DialogTitle>
          <DialogDescription>Give your new workflow a name. You can edit everything else in the editor.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="new-workflow-name">Name</Label>
            <Input id="new-workflow-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="My workflow" autoFocus />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="new-workflow-description">Description</Label>
            <Textarea id="new-workflow-description" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What does this workflow do?" />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setDialogOpen(false)}>Cancel</Button>
          <Button disabled={!name.trim() || isPending} onClick={() => create({ name: name.trim(), description })}>
            {isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            Create
          </Button>
        </DialogFooter>
      </Dialog>

      {renaming && (
        <RenameDialog
          workflow={renaming}
          pending={rename.isPending}
          onClose={() => setRenaming(null)}
          onSave={(n, d) => rename.mutate({ id: renaming.id, name: n, description: d }, { onSuccess: () => setRenaming(null) })}
        />
      )}

      {deleting && (
        <Dialog open onOpenChange={(o) => !o && setDeleting(null)}>
          <DialogHeader>
            <DialogTitle>Delete “{deleting.name}”?</DialogTitle>
            <DialogDescription>
              The workflow, all of its versions and its execution history are permanently deleted. Consider archiving instead.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleting(null)}>Cancel</Button>
            <Button variant="destructive" disabled={del.isPending} onClick={() => del.mutate(deleting.id, { onSuccess: () => setDeleting(null) })}>
              Delete workflow
            </Button>
          </DialogFooter>
        </Dialog>
      )}
    </div>
  )
}

function RenameDialog({ workflow, pending, onClose, onSave }: {
  workflow: WorkflowSummary; pending: boolean; onClose: () => void; onSave: (name: string, description: string) => void
}) {
  const [name, setName] = useState(workflow.name)
  const [description, setDescription] = useState(workflow.description ?? '')
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogHeader><DialogTitle>Edit workflow details</DialogTitle></DialogHeader>
      <div className="space-y-3">
        <div className="space-y-1.5">
          <Label htmlFor="rename-name">Name</Label>
          <Input id="rename-name" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="rename-desc">Description</Label>
          <Textarea id="rename-desc" value={description} onChange={(e) => setDescription(e.target.value)} />
        </div>
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button disabled={!name.trim() || pending} onClick={() => onSave(name.trim(), description)}>Save</Button>
      </DialogFooter>
    </Dialog>
  )
}
