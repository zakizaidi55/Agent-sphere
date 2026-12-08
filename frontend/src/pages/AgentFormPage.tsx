import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { useCreateAgent } from '@/features/agents/api'
import { agentFormDefaults, agentFormSchema, type AgentFormValues } from '@/features/agents/form-schema'
import { zodResolver } from '@hookform/resolvers/zod'
import { Loader2 } from 'lucide-react'
import { useForm } from 'react-hook-form'
import { useNavigate } from 'react-router-dom'

function parseJsonSchema(raw: string): Record<string, unknown> {
  if (!raw.trim()) return {}
  return JSON.parse(raw) as Record<string, unknown>
}

export function AgentFormPage() {
  const navigate = useNavigate()
  const { mutate: createAgent, isPending, error } = useCreateAgent({
    onSuccess: (detail) => navigate(`/agents/${detail.agent.id}`),
  })

  const form = useForm<AgentFormValues>({
    resolver: zodResolver(agentFormSchema),
    defaultValues: agentFormDefaults,
    mode: 'onSubmit',
  })

  const onSubmit = (values: AgentFormValues) => {
    try {
      const inputSchema = parseJsonSchema(values.input_schema)
      const outputSchema = parseJsonSchema(values.output_schema)

      createAgent({
        name: values.name,
        description: values.description,
        version: {
          role: values.role,
          system_prompt: values.system_prompt,
          model_provider: values.model_provider,
          model_name: values.model_name,
          temperature: values.temperature,
          max_tokens: values.max_tokens,
          timeout: values.timeout,
          input_schema: inputSchema,
          output_schema: outputSchema,
          configuration: { user_prompt: values.user_prompt },
          tools: [],
          knowledge_bases: [],
        },
      })
    } catch (jsonError) {
      form.setError('input_schema', {
        type: 'validate',
        message: 'Input/Output schema must be valid JSON',
      })
      form.setError('output_schema', {
        type: 'validate',
        message: 'Input/Output schema must be valid JSON',
      })
    }
  }

  return (
    <div className="mx-auto max-w-4xl p-8">
      <div className="mb-6">
        <h1 className="text-xl font-semibold">Create Agent</h1>
        <p className="text-sm text-muted-foreground">
          Configure reusable AI behavior for workflow nodes.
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
              <Input id="model-name" {...form.register('model_name')} placeholder="gpt-4o-mini" />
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
          <h2 className="mb-2 text-sm font-semibold">5. Tools</h2>
          <p className="text-xs text-muted-foreground">Tool assignment UI will be enabled once tool inventory APIs are available.</p>
        </section>

        <section className="rounded-lg border p-4">
          <h2 className="mb-2 text-sm font-semibold">6. Knowledge Base</h2>
          <p className="text-xs text-muted-foreground">Knowledge base assignment UI will be enabled once knowledge base APIs are available.</p>
        </section>

        <section className="rounded-lg border p-4">
          <h2 className="mb-2 text-sm font-semibold">7. Advanced Settings</h2>
          <p className="text-xs text-muted-foreground">Execution limits are enforced server-side (token/timeouts/input size). Additional per-agent limits can be layered here in a future pass.</p>
        </section>

        {error && <p className="text-sm text-destructive">{error.message}</p>}

        <div className="flex items-center gap-2">
          <Button type="submit" disabled={isPending}>
            {isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            Create Agent
          </Button>
          <Button type="button" variant="outline" onClick={() => navigate('/agents')}>
            Cancel
          </Button>
        </div>
      </form>
    </div>
  )
}
