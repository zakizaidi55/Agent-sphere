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
import { Loader2, Play, UploadCloud } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

export function AgentDetailPage() {
  const { agentId } = useParams<{ agentId: string }>()
  const { data, isLoading, isError } = useAgent(agentId)
  const { data: versions } = useAgentVersions(agentId)
  const { data: executions } = useAgentExecutions(agentId)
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
      <div className="flex h-screen items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    )
  }

  if (isError || !data) {
    return (
      <div className="flex h-screen items-center justify-center text-sm text-muted-foreground">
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
    <div className="mx-auto max-w-6xl p-8">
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
          <Link to="/agents">
            <Button variant="outline">Back</Button>
          </Link>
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
    </div>
  )
}
