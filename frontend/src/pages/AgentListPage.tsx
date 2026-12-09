import { usePermissions } from '@/app/usePermissions'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { useAgents, useDeleteAgent, useDuplicateAgent, useUpdateAgent } from '@/features/agents/api'
import type { AgentRead } from '@/types/agent'
import { Archive, ArchiveRestore, Copy, Pencil, Plus, Search, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

type Filter = 'active' | 'all' | 'draft' | 'published' | 'archived'

export function AgentListPage() {
  const { data: agents, isLoading, error } = useAgents()
  const { can } = usePermissions()
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('active')
  const [deleting, setDeleting] = useState<AgentRead | null>(null)
  const duplicate = useDuplicateAgent()
  const update = useUpdateAgent({ meta: { success: 'Agent updated' } })
  const del = useDeleteAgent({ meta: { success: 'Agent deleted' }, onSuccess: () => setDeleting(null) })

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return (agents ?? []).filter((a) => {
      if (filter === 'active' && a.status === 'archived') return false
      if ((filter === 'draft' || filter === 'published' || filter === 'archived') && a.status !== filter) return false
      return !q || a.name.toLowerCase().includes(q) || (a.description ?? '').toLowerCase().includes(q)
    })
  }, [agents, query, filter])

  return (
    <div className="mx-auto max-w-6xl p-4 md:p-8">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">Agents</h1>
          <p className="text-sm text-muted-foreground">Build reusable AI agents for workflow nodes.</p>
        </div>
        {can('agent:create') && (
          <Link to="/agents/new">
            <Button><Plus className="h-4 w-4" />Create agent</Button>
          </Link>
        )}
      </div>

      <div className="mb-6 flex flex-wrap gap-2">
        <div className="flex min-w-60 flex-1 items-center gap-2 rounded-lg border px-3 py-1">
          <Search className="h-4 w-4 text-muted-foreground" />
          <Input aria-label="Search agents" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search agents"
            className="border-none shadow-none focus-visible:ring-0" />
        </div>
        <Select aria-label="Filter agents" className="w-auto" value={filter} onChange={(e) => setFilter(e.target.value as Filter)}>
          <option value="active">Active (not archived)</option>
          <option value="all">All</option>
          <option value="draft">Draft</option>
          <option value="published">Published</option>
          <option value="archived">Archived</option>
        </Select>
      </div>

      {isLoading && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3" aria-busy="true">
          {[0, 1, 2].map((i) => <Skeleton key={i} className="h-40" />)}
        </div>
      )}
      {error && <p role="alert" className="text-sm text-destructive">{(error as Error).message}</p>}
      {!isLoading && !error && filtered.length === 0 && (
        <div className="rounded-lg border border-dashed p-16 text-center text-sm text-muted-foreground">
          {(agents?.length ?? 0) === 0 ? 'No agents yet. Create your first agent to get started.' : 'No agents found.'}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        {filtered.map((agent) => (
          <Card key={agent.id} className="h-full transition-shadow hover:shadow-md">
            <Link to={`/agents/${agent.id}`} aria-label={`Open ${agent.name}`}>
              <CardHeader>
                <div className="flex items-center justify-between gap-2">
                  <CardTitle className="line-clamp-1">{agent.name}</CardTitle>
                  <Badge variant={agent.status === 'published' ? 'success' : agent.status === 'archived' ? 'outline' : 'secondary'}>
                    {agent.status}
                  </Badge>
                </div>
                <CardDescription className="line-clamp-2">{agent.description || 'No description'}</CardDescription>
              </CardHeader>
            </Link>
            <CardContent className="space-y-2 text-xs text-muted-foreground">
              <p>Published version: {agent.published_version_number ?? 'none'}</p>
              <p>Updated: {new Date(agent.updated_at).toLocaleString()}</p>
              <div className="flex gap-1">
                {can('agent:update') && (
                  <Link to={`/agents/${agent.id}/edit`} aria-label={`Edit ${agent.name}`}>
                    <Button size="icon" variant="ghost"><Pencil className="h-3.5 w-3.5" /></Button>
                  </Link>
                )}
                {can('agent:create') && (
                  <Button size="icon" variant="ghost" aria-label={`Duplicate ${agent.name}`} disabled={duplicate.isPending} onClick={() => duplicate.mutate(agent.id)}>
                    <Copy className="h-3.5 w-3.5" />
                  </Button>
                )}
                {can('agent:update') && (
                  <Button size="icon" variant="ghost"
                    aria-label={agent.status === 'archived' ? `Restore ${agent.name}` : `Archive ${agent.name}`}
                    onClick={() => update.mutate({ agentId: agent.id, payload: { status: agent.status === 'archived' ? 'draft' : 'archived' } })}>
                    {agent.status === 'archived' ? <ArchiveRestore className="h-3.5 w-3.5" /> : <Archive className="h-3.5 w-3.5" />}
                  </Button>
                )}
                {can('agent:delete') && (
                  <Button size="icon" variant="ghost" aria-label={`Delete ${agent.name}`} onClick={() => setDeleting(agent)}>
                    <Trash2 className="h-3.5 w-3.5 text-destructive" />
                  </Button>
                )}
              </div>
            </CardContent>
          </Card>
        ))}
      </div>

      {deleting && (
        <Dialog open onOpenChange={(o) => !o && setDeleting(null)}>
          <DialogHeader>
            <DialogTitle>Delete “{deleting.name}”?</DialogTitle>
            <DialogDescription>All versions and execution history of this agent are permanently deleted. Consider archiving instead.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleting(null)}>Cancel</Button>
            <Button variant="destructive" disabled={del.isPending} onClick={() => del.mutate(deleting.id)}>Delete agent</Button>
          </DialogFooter>
        </Dialog>
      )}
    </div>
  )
}
