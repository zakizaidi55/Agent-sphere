import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import {
  useAgent,
  useAgentExecutions,
  useAgentVersions,
  usePublishAgent,
  useTestAgent,
  useUpdateAgent,
} from '@/features/agents/api'
import { useKnowledgeBases } from '@/features/knowledge/api'
import { usePermissions } from '@/app/usePermissions'
import { Dialog, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useDeleteAgent, useDuplicateAgent } from '@/features/agents/api'
import { Copy, Loader2, Pencil, Play, Trash2, UploadCloud } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

export function AgentDetailPage() {
  const { agentId } = useParams<{ agentId: string }>()
  const { data, isLoading, isError } = useAgent(agentId)
  const { data: versions } = useAgentVersions(agentId)
  const { data: executions } = useAgentExecutions(agentId)
  const { data: allKbs } = useKnowledgeBases()
  const { can } = usePermissions()
  const navigate = useNavigate()
  const duplicate = useDuplicateAgent()
  const del = useDeleteAgent({ onSuccess: () => navigate('/agents') })
  const [confirmDelete, setConfirmDelete] = useState(false)
  const { mutate: publish, isPending: isPublishing } = usePublishAgent()
  const { mutate: testAgent, isPending: isTesting, error: testError } = useTestAgent()
  const { mutate: updateAgent, isPending: isSaving } = useUpdateAgent()

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [testInput, setTestInput] = useState('{"question":"hello"}')

  const latestExecution = useMemo(() => executions?.[0], [executions])

  if (!agentId) return null

  if (isLoading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    )
  }

  if (isError || !data) {
    return (
      <div className="flex h-64 items-center justify-center text-sm text-muted-foreground">
        Agent not found.
      </div>
    )
  }

  const agent = data.agent
  const draft = data.draft

  const submitMetadata = () => {
    updateAgent({
      agentId,
      payload: {
        name: name.trim() || agent.name,
        description: description.trim() || agent.description || '',
      },
    })
  }

  const runTest = () => {
    let parsed: Record<string, unknown> = {}
    try {
      parsed = JSON.parse(testInput) as Record<string, unknown>
    } catch {
      return
    }

    testAgent({
      agentId,
      payload: { input: parsed },
    })
  }

  return (
    <div className="mx-auto max-w-6xl p-4 md:p-8">
      <div className="mb-4 flex items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{agent.name}</h1>
          <p className="text-sm text-muted-foreground">{agent.description || 'No description'}</p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant={agent.status === 'published' ? 'success' : 'secondary'}>
            {agent.status}
          </Badge>
          <Button variant="outline" onClick={() => publish(agentId)} disabled={isPublishing}>
            {isPublishing ? <Loader2 className="h-4 w-4 animate-spin" /> : <UploadCloud className="h-4 w-4" />}
            Publish
          </Button>
          {can('agent:update') && (
            <Link to={`/agents/${agentId}/edit`}>
              <Button variant="outline"><Pencil className="h-4 w-4" />Edit</Button>
            </Link>
          )}
          {can('agent:create') && (
            <Button variant="outline" disabled={duplicate.isPending} onClick={() => duplicate.mutate(agentId, { onSuccess: (d) => navigate(`/agents/${d.agent.id}`) })}>
              <Copy className="h-4 w-4" />Duplicate
            </Button>
          )}
          {can('agent:delete') && (
            <Button variant="destructive" onClick={() => setConfirmDelete(true)}><Trash2 className="h-4 w-4" />Delete</Button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <section className="rounded-lg border p-4 lg:col-span-2">
          <h2 className="mb-3 text-sm font-semibold">Overview</h2>
          <div className="space-y-3">
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={agent.name} />
            <Textarea value={description} onChange={(e) => setDescription(e.target.value)} placeholder={agent.description || 'Description'} />
            <div className="flex items-center gap-2">
              <Button onClick={submitMetadata} disabled={isSaving}>
                {isSaving && <Loader2 className="h-4 w-4 animate-spin" />}
                Save metadata
              </Button>
              <span className="text-xs text-muted-foreground">
                Published version: {agent.published_version_number ?? 'none'}
              </span>
            </div>
          </div>
        </section>

        <section className="rounded-lg border p-4">
          <h2 className="mb-3 text-sm font-semibold">Model Configuration</h2>
          <div className="space-y-1 text-xs text-muted-foreground">
            <p>Provider: {draft.model_provider}</p>
            <p>Model: {draft.model_name}</p>
            <p>Temperature: {draft.temperature}</p>
            <p>Max tokens: {draft.max_tokens}</p>
            <p>Timeout: {draft.timeout}s</p>
          </div>
        </section>
      </div>

      <section className="mt-4 rounded-lg border p-4">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold">Tools (draft version)</h2>
          <Link className="text-xs underline" to="/tools">
            Tool catalog &amp; history
          </Link>
        </div>
        {draft.tools.length === 0 ? (
          <p className="text-xs text-muted-foreground">No tools enabled for this agent.</p>
        ) : (
          <ul className="space-y-1.5 text-xs">
            {draft.tools.map((tool) => {
              const cfg = tool.configuration as {
                connectionId?: string
                approval?: { mode?: string }
              }
              return (
                <li key={tool.id} className="flex flex-wrap items-center gap-2 rounded border p-2">
                  <span className="font-mono">{tool.tool_key}</span>
                  <Badge variant={tool.permissions.includes('write') ? 'warning' : 'secondary'}>
                    {tool.permissions.includes('write') ? 'read + write' : 'read only'}
                  </Badge>
                  {cfg.approval?.mode && cfg.approval.mode !== 'never' && (
                    <Badge variant="outline">approval: {cfg.approval.mode}</Badge>
                  )}
                  {!cfg.connectionId && <span className="text-muted-foreground">no connection selected</span>}
                </li>
              )
            })}
          </ul>
        )}
      </section>

      <section className="mt-4 rounded-lg border p-4">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold">Knowledge bases (draft version)</h2>
          <Link className="text-xs underline" to="/knowledge">
            Manage knowledge bases
          </Link>
        </div>
        {draft.knowledge_bases.length === 0 ? (
          <p className="text-xs text-muted-foreground">No knowledge bases assigned: this agent cannot search documents.</p>
        ) : (
          <ul className="space-y-1.5 text-xs">
            {draft.knowledge_bases.map((kb) => {
              const info = allKbs?.find((k) => k.id === kb.knowledge_base_id)
              return (
                <li key={kb.id} className="flex flex-wrap items-center gap-2 rounded border p-2">
                  {info ? (
                    <Link className="font-medium underline" to={`/knowledge/${info.id}`}>
                      {info.name}
                    </Link>
                  ) : (
                    <span className="font-mono">{kb.knowledge_base_id}</span>
                  )}
                  {info && !info.enabled && <Badge variant="secondary">disabled</Badge>}
                  {Object.entries(kb.retrieval_configuration).map(([k, v]) => (
                    <Badge key={k} variant="outline">
                      {k}: {String(v)}
                    </Badge>
                  ))}
                </li>
              )
            })}
          </ul>
        )}
      </section>

      <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section className="rounded-lg border p-4">
          <h2 className="mb-3 text-sm font-semibold">Versions</h2>
          <div className="space-y-2">
            {versions?.map((version) => (
              <div key={version.id} className="rounded border p-2 text-xs">
                <p className="font-medium">Version {version.version_number}</p>
                <p className="text-muted-foreground">
                  {version.status} · {new Date(version.created_at).toLocaleString()}
                </p>
              </div>
            ))}
          </div>
        </section>

        <section className="rounded-lg border p-4">
          <h2 className="mb-3 text-sm font-semibold">Agent Testing</h2>
          <Textarea
            value={testInput}
            onChange={(e) => setTestInput(e.target.value)}
            className="mb-2 font-mono text-xs"
          />
          <Button onClick={runTest} disabled={isTesting}>
            {isTesting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            Run test
          </Button>
          {testError && <p className="mt-2 text-xs text-destructive">{testError.message}</p>}
          {latestExecution && (
            <div className="mt-3 rounded border p-2 text-xs">
              <p>Status: {latestExecution.status}</p>
              <p>Duration: {latestExecution.duration_ms ?? 'n/a'} ms</p>
              <p>Tokens: {JSON.stringify(latestExecution.token_usage)}</p>
              {Array.isArray((latestExecution.output_payload as { citations?: unknown[] } | null)?.citations) && (
                <div data-testid="citations" className="mt-1">
                  <p className="font-medium">Sources cited</p>
                  <ul className="list-disc pl-4">
                    {(
                      (latestExecution.output_payload as { citations: { citation: string; filename: string; page: string | null }[] })
                        .citations
                    ).map((c) => (
                      <li key={c.citation}>
                        [{c.citation}] {c.filename}
                        {c.page ? ` (p. ${c.page})` : ''}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {latestExecution.error_message && (
                <p className="text-destructive">Error: {latestExecution.error_message}</p>
              )}
              {latestExecution.output_payload && (
                <pre className="mt-1 overflow-x-auto rounded bg-muted p-2">
                  {JSON.stringify(latestExecution.output_payload, null, 2)}
                </pre>
              )}
            </div>
          )}
        </section>
      </div>
      {confirmDelete && (
        <Dialog open onOpenChange={(o) => !o && setConfirmDelete(false)}>
          <DialogHeader>
            <DialogTitle>Delete “{agent.name}”?</DialogTitle>
            <DialogDescription>
              All versions and the agent's execution history are permanently deleted. Workflows that reference it will fail until updated.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmDelete(false)}>Cancel</Button>
            <Button variant="destructive" disabled={del.isPending} onClick={() => del.mutate(agentId)}>Delete agent</Button>
          </DialogFooter>
        </Dialog>
      )}
    </div>
  )
}
