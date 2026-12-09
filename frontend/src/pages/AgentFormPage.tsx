import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { useAgent, useCreateAgent, useCreateAgentVersion, useUpdateAgent } from '@/features/agents/api'
import {
  autoRetrieveFromVersion,
  formValuesFromVersion,
  kbDraftsFromVersion,
  toolDraftsFromVersion,
} from '@/features/agents/helpers'
import { Skeleton } from '@/components/ui/skeleton'
import {
  agentFormDefaults,
  agentFormSchema,
  type AgentFormInput,
  type AgentFormValues,
} from '@/features/agents/form-schema'
import { AgentKnowledgeEditor } from '@/features/knowledge/AgentKnowledgeEditor'
import { buildKnowledgePayload } from '@/features/knowledge/helpers'
import type { AgentKbDraft } from '@/types/knowledge'
import { AgentToolsEditor } from '@/features/tools/AgentToolsEditor'
import { apiErrorMessage, useToolCatalog } from '@/features/tools/api'
import { buildToolPayload } from '@/features/tools/helpers'
import type { AgentToolDraft } from '@/types/tools'
import { zodResolver } from '@hookform/resolvers/zod'
import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { useNavigate, useParams } from 'react-router-dom'
import type { AgentVersionConfig } from '@/types/agent'

function parseJsonSchema(raw: string): Record<string, unknown> {
  if (!raw.trim()) return {}
  return JSON.parse(raw) as Record<string, unknown>
}

interface FormProps {
  mode: 'create' | 'edit'
  defaults: AgentFormInput
  initialTools: AgentToolDraft[]
  initialKbs: AgentKbDraft[]
  initialAutoRetrieve: boolean
  isPending: boolean
  error: Error | null
  cancelTo: string
  onSave: (values: { name: string; description: string }, version: AgentVersionConfig) => void
}

function AgentForm({ mode, defaults, initialTools, initialKbs, initialAutoRetrieve, isPending, error, cancelTo, onSave }: FormProps) {
  const navigate = useNavigate()
  const [toolDrafts, setToolDrafts] = useState<AgentToolDraft[]>(initialTools)
  const [kbDrafts, setKbDrafts] = useState<AgentKbDraft[]>(initialKbs)
  const [autoRetrieve, setAutoRetrieve] = useState(initialAutoRetrieve)
  const { data: catalog } = useToolCatalog()

  const form = useForm<AgentFormInput, unknown, AgentFormValues>({
    resolver: zodResolver(agentFormSchema),
    defaultValues: defaults,
    mode: 'onSubmit',
  })

  const onSubmit = (values: AgentFormValues) => {
    try {
      const inputSchema = parseJsonSchema(values.input_schema)
      const outputSchema = parseJsonSchema(values.output_schema)
      onSave({ name: values.name, description: values.description ?? '' }, {
        role: values.role,
        system_prompt: values.system_prompt,
        model_provider: values.model_provider,
        model_name: values.model_name,
        temperature: values.temperature,
        max_tokens: values.max_tokens,
        timeout: values.timeout,
        input_schema: inputSchema,
        output_schema: outputSchema,
        configuration: {
          user_prompt: values.user_prompt,
          ...(kbDrafts.length > 0 && !autoRetrieve ? { autoRetrieve: false } : {}),
        },
        tools: buildToolPayload(toolDrafts, catalog?.tools ?? []),
        knowledge_bases: buildKnowledgePayload(kbDrafts),
      })
    } catch {
      const message = 'Input/Output schema must be valid JSON'
      form.setError('input_schema', { type: 'validate', message })
      form.setError('output_schema', { type: 'validate', message })
    }
  }

  return (
    <div className="mx-auto max-w-4xl p-4 md:p-8">
      <div className="mb-6">
        <h1 className="text-xl font-semibold">{mode === 'edit' ? 'Edit agent' : 'Create Agent'}</h1>
        <p className="text-sm text-muted-foreground">
          {mode === 'edit' ? 'Saving creates a new draft version; published versions stay unchanged until you publish the draft.' : 'Configure reusable AI behavior for workflow nodes.'}
        </p>
      </div>

      <form className="space-y-6" onSubmit={form.handleSubmit(onSubmit)}>
        <section className="rounded-lg border p-4">
          <h2 className="mb-4 text-sm font-semibold">1. Basic Information</h2>
          <div className="space-y-3">
            <div className="space-y-1.5">
              <Label htmlFor="agent-name">Name</Label>
              <Input id="agent-name" {...form.register('name')} placeholder="Customer Support Agent" />
              {form.formState.errors.name && (
                <p className="text-xs text-destructive">{form.formState.errors.name.message}</p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="agent-description">Description</Label>
              <Textarea id="agent-description" {...form.register('description')} placeholder="What this agent does" />
            </div>
          </div>
        </section>

        <section className="rounded-lg border p-4">
          <h2 className="mb-4 text-sm font-semibold">2. Instructions</h2>
          <div className="space-y-3">
            <div className="space-y-1.5">
              <Label htmlFor="agent-role">Role</Label>
              <Input id="agent-role" {...form.register('role')} placeholder="assistant" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="agent-system-prompt">System instructions</Label>
              <Textarea id="agent-system-prompt" {...form.register('system_prompt')} placeholder="You are a helpful assistant" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="agent-user-prompt">User prompt template</Label>
              <Textarea id="agent-user-prompt" {...form.register('user_prompt')} placeholder="Answer: {input[question]}" />
            </div>
          </div>
        </section>

        <section className="rounded-lg border p-4">
          <h2 className="mb-4 text-sm font-semibold">3. Model Configuration</h2>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="model-provider">Provider</Label>
              <Input id="model-provider" value="openai" disabled />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="model-name">Model name</Label>
              <Input id="model-name" {...form.register('model_name')} placeholder="llama3.2:1b" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="temperature">Temperature</Label>
              <Input id="temperature" type="number" step="0.1" {...form.register('temperature', { valueAsNumber: true })} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="max-tokens">Max output tokens</Label>
              <Input id="max-tokens" type="number" {...form.register('max_tokens', { valueAsNumber: true })} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="timeout">Timeout (seconds)</Label>
              <Input id="timeout" type="number" {...form.register('timeout', { valueAsNumber: true })} />
            </div>
          </div>
        </section>

        <section className="rounded-lg border p-4">
          <h2 className="mb-4 text-sm font-semibold">4. Input/Output Schema</h2>
          <div className="space-y-3">
            <div className="space-y-1.5">
              <Label htmlFor="input-schema">Input schema (JSON)</Label>
              <Textarea id="input-schema" {...form.register('input_schema')} className="font-mono text-xs" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="output-schema">Output schema (JSON)</Label>
              <Textarea id="output-schema" {...form.register('output_schema')} className="font-mono text-xs" />
            </div>
          </div>
        </section>

        <section className="rounded-lg border p-4">
          <h2 className="mb-3 text-sm font-semibold">5. Tools</h2>
          <AgentToolsEditor value={toolDrafts} onChange={setToolDrafts} />
        </section>

        <section className="rounded-lg border p-4">
          <h2 className="mb-3 text-sm font-semibold">6. Knowledge Base</h2>
          <AgentKnowledgeEditor
            value={kbDrafts}
            onChange={setKbDrafts}
            autoRetrieve={autoRetrieve}
            onAutoRetrieveChange={setAutoRetrieve}
          />
        </section>

        <section className="rounded-lg border p-4">
          <h2 className="mb-2 text-sm font-semibold">7. Advanced Settings</h2>
          <p className="text-xs text-muted-foreground">Execution limits are enforced server-side (token/timeouts/input size). Additional per-agent limits can be layered here in a future pass.</p>
        </section>

        {error && (
          <p role="alert" className="text-sm text-destructive">
            {apiErrorMessage(error)}
          </p>
        )}

        <div className="flex items-center gap-2">
          <Button type="submit" disabled={isPending}>
            {isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            {mode === 'edit' ? 'Save as new version' : 'Create Agent'}
          </Button>
          <Button type="button" variant="outline" onClick={() => navigate(cancelTo)}>
            Cancel
          </Button>
        </div>
      </form>
    </div>
  )
}

export function AgentFormPage() {
  const { agentId } = useParams<{ agentId: string }>()
  return agentId ? <EditAgent agentId={agentId} /> : <CreateAgent />
}

function CreateAgent() {
  const navigate = useNavigate()
  const { mutate, isPending, error } = useCreateAgent({
    onSuccess: (detail) => navigate(`/agents/${detail.agent.id}`),
  })
  return (
    <AgentForm
      mode="create"
      defaults={agentFormDefaults}
      initialTools={[]}
      initialKbs={[]}
      initialAutoRetrieve
      isPending={isPending}
      error={error}
      cancelTo="/agents"
      onSave={(v, version) => mutate({ name: v.name, description: v.description, version })}
    />
  )
}

function EditAgent({ agentId }: { agentId: string }) {
  const navigate = useNavigate()
  const { data, isLoading, error } = useAgent(agentId)
  const update = useUpdateAgent()
  const createVersion = useCreateAgentVersion()
  if (isLoading) return <div className="mx-auto max-w-4xl space-y-3 p-8"><Skeleton className="h-8 w-48" /><Skeleton className="h-64 w-full" /></div>
  if (error || !data) return <p role="alert" className="p-8 text-sm text-destructive">{(error as Error | null)?.message ?? 'Agent not found'}</p>
  const draft = data.draft
  return (
    <AgentForm
      key={draft.id}
      mode="edit"
      defaults={{ ...formValuesFromVersion(draft), name: data.agent.name, description: data.agent.description ?? '' }}
      initialTools={toolDraftsFromVersion(draft)}
      initialKbs={kbDraftsFromVersion(draft)}
      initialAutoRetrieve={autoRetrieveFromVersion(draft)}
      isPending={createVersion.isPending || update.isPending}
      error={(createVersion.error ?? update.error) as Error | null}
      cancelTo={`/agents/${agentId}`}
      onSave={async (v, version) => {
        try {
          if (v.name !== data.agent.name || v.description !== (data.agent.description ?? '')) {
            await update.mutateAsync({ agentId, payload: { name: v.name, description: v.description } })
          }
          await createVersion.mutateAsync({ agentId, version })
          navigate(`/agents/${agentId}`)
        } catch {
          /* surfaced through the mutation errors above */
        }
      }}
    />
  )
}
