import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { Separator } from '@/components/ui/separator'
import { Textarea } from '@/components/ui/textarea'
import { useWorkflowEditorStore } from '@/features/workflows/editor-store'
import { useAgents } from '@/features/agents/api'
import { CONDITION_OPERATORS, NODE_TYPE_METADATA } from '@/types/workflow'
import type {
  AIAgentConfig,
  ApiRequestConfig,
  ConditionConfig,
  DelayConfig,
  HttpMethod,
  HumanApprovalConfig,
  ManualTriggerConfig,
  OutputConfig,
  OutputFormat,
  ScheduleTriggerConfig,
  TransformDataConfig,
  TransformMode,
  WebhookTriggerConfig,
} from '@/types/workflow'
import { Trash2, X } from 'lucide-react'

function Field({
  label,
  children,
}: {
  label: string
  children: React.ReactNode
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label className="text-xs text-muted-foreground">{label}</Label>
      {children}
    </div>
  )
}

function ManualTriggerFields({
  config,
  onChange,
}: {
  config: ManualTriggerConfig
  onChange: (config: ManualTriggerConfig) => void
}) {
  return (
    <Field label="Description">
      <Textarea
        value={config.description ?? ''}
        onChange={(e) => onChange({ ...config, description: e.target.value })}
        placeholder="Optional description shown to operators"
      />
    </Field>
  )
}

function AIAgentFields({
  config,
  onChange,
}: {
  config: AIAgentConfig
  onChange: (config: AIAgentConfig) => void
}) {
  const { data: agents } = useAgents()

  return (
    <>
      <Field label="Managed agent (optional)">
        <Select
          value={config.agent_id ?? ''}
          onChange={(e) =>
            onChange({
              ...config,
              agent_id: e.target.value || undefined,
            })
          }
        >
          <option value="">Custom prompt mode</option>
          {agents?.map((agent) => (
            <option key={agent.id} value={agent.id}>
              {agent.name}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Agent version (optional)">
        <Input
          type="number"
          min={1}
          value={config.agent_version_number ?? ''}
          onChange={(e) =>
            onChange({
              ...config,
              agent_version_number: e.target.value
                ? Number(e.target.value)
                : undefined,
            })
          }
          placeholder="Use published version when empty"
        />
      </Field>
      <Field label="Model">
        <Input
          value={config.model}
          onChange={(e) => onChange({ ...config, model: e.target.value })}
          placeholder="gpt-4o-mini"
        />
      </Field>
      <Field label="System prompt">
        <Textarea
          rows={4}
          value={config.system_prompt}
          onChange={(e) =>
            onChange({ ...config, system_prompt: e.target.value })
          }
          placeholder="You are a helpful assistant..."
        />
      </Field>
      <Field label="User prompt">
        <Textarea
          rows={4}
          value={config.user_prompt}
          onChange={(e) => onChange({ ...config, user_prompt: e.target.value })}
          placeholder="Research {{ input.topic }}"
        />
      </Field>
      <div className="grid grid-cols-2 gap-2">
        <Field label="Temperature">
          <Input
            type="number"
            step={0.1}
            min={0}
            max={2}
            value={config.temperature}
            onChange={(e) =>
              onChange({ ...config, temperature: Number(e.target.value) })
            }
          />
        </Field>
        <Field label="Max tokens">
          <Input
            type="number"
            min={1}
            value={config.maxTokens}
            onChange={(e) =>
              onChange({ ...config, maxTokens: Number(e.target.value) })
            }
          />
        </Field>
      </div>
      <Field label="Tools (comma separated)">
        <Input
          value={config.tools.join(', ')}
          onChange={(e) =>
            onChange({
              ...config,
              tools: e.target.value
                .split(',')
                .map((t) => t.trim())
                .filter(Boolean),
            })
          }
          placeholder="search, calculator"
        />
      </Field>
    </>
  )
}

function ApiRequestFields({
  config,
  onChange,
}: {
  config: ApiRequestConfig
  onChange: (config: ApiRequestConfig) => void
}) {
  const methods: HttpMethod[] = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']
  return (
    <>
      <div className="grid grid-cols-[100px_1fr] gap-2">
        <Field label="Method">
          <Select
            value={config.method}
            onChange={(e) =>
              onChange({ ...config, method: e.target.value as HttpMethod })
            }
          >
            {methods.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="URL">
          <Input
            value={config.url}
            onChange={(e) => onChange({ ...config, url: e.target.value })}
            placeholder="https://api.example.com/resource"
          />
        </Field>
      </div>
      <Field label="Body (JSON)">
        <Textarea
          rows={4}
          value={config.body ?? ''}
          onChange={(e) => onChange({ ...config, body: e.target.value })}
          placeholder="{}"
        />
      </Field>
      <Field label="Timeout (ms)">
        <Input
          type="number"
          min={1}
          value={config.timeoutMs}
          onChange={(e) =>
            onChange({ ...config, timeoutMs: Number(e.target.value) })
          }
        />
      </Field>
    </>
  )
}

function ConditionFields({
  config,
  onChange,
}: {
  config: ConditionConfig
  onChange: (config: ConditionConfig) => void
}) {
  return (
    <>
      <Field label="Field">
        <Input
          value={config.field}
          onChange={(e) => onChange({ ...config, field: e.target.value })}
          placeholder="node_outputs.api_1.status"
        />
      </Field>
      <Field label="Operator">
        <Select
          value={config.operator}
          onChange={(e) =>
            onChange({
              ...config,
              operator: e.target.value as ConditionConfig['operator'],
            })
          }
        >
          {CONDITION_OPERATORS.map((op) => (
            <option key={op} value={op}>
              {op}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Value">
        <Input
          value={config.value}
          onChange={(e) => onChange({ ...config, value: e.target.value })}
          placeholder="success"
        />
      </Field>
    </>
  )
}

function HumanApprovalFields({
  config,
  onChange,
}: {
  config: HumanApprovalConfig
  onChange: (config: HumanApprovalConfig) => void
}) {
  return (
    <>
      <Field label="Approver roles (comma separated)">
        <Input
          value={config.approverRoles.join(', ')}
          onChange={(e) =>
            onChange({
              ...config,
              approverRoles: e.target.value
                .split(',')
                .map((t) => t.trim())
                .filter(Boolean),
            })
          }
          placeholder="admin, manager"
        />
      </Field>
      <Field label="Instructions">
        <Textarea
          rows={3}
          value={config.instructions}
          onChange={(e) =>
            onChange({ ...config, instructions: e.target.value })
          }
        />
      </Field>
      <Field label="Timeout (hours)">
        <Input
          type="number"
          min={1}
          value={config.timeoutHours ?? ''}
          onChange={(e) =>
            onChange({
              ...config,
              timeoutHours: e.target.value
                ? Number(e.target.value)
                : undefined,
            })
          }
        />
      </Field>
    </>
  )
}

function OutputFields({
  config,
  onChange,
}: {
  config: OutputConfig
  onChange: (config: OutputConfig) => void
}) {
  const formats: OutputFormat[] = ['json', 'text']
  return (
    <>
      <Field label="Output key">
        <Input
          value={config.output_key}
          onChange={(e) => onChange({ ...config, output_key: e.target.value })}
          placeholder="result"
        />
      </Field>
      <Field label="Format">
        <Select
          value={config.format}
          onChange={(e) =>
            onChange({ ...config, format: e.target.value as OutputFormat })
          }
        >
          {formats.map((f) => (
            <option key={f} value={f}>
              {f}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Template">
        <Textarea
          rows={3}
          value={config.template ?? ''}
          onChange={(e) => onChange({ ...config, template: e.target.value })}
          placeholder="{{ agent.response }}"
        />
      </Field>
    </>
  )
}

function ScheduleTriggerFields({
  config,
  onChange,
}: {
  config: ScheduleTriggerConfig
  onChange: (config: ScheduleTriggerConfig) => void
}) {
  return (
    <>
      <Field label="Cron expression">
        <Input
          value={config.cronExpression}
          onChange={(e) => onChange({ ...config, cronExpression: e.target.value })}
          placeholder="0 9 * * MON"
        />
      </Field>
      <Field label="Timezone">
        <Input
          value={config.timezone}
          onChange={(e) => onChange({ ...config, timezone: e.target.value })}
          placeholder="UTC"
        />
      </Field>
      <Field label="Enabled">
        <Select
          value={config.enabled ? 'true' : 'false'}
          onChange={(e) => onChange({ ...config, enabled: e.target.value === 'true' })}
        >
          <option value="true">Enabled</option>
          <option value="false">Disabled</option>
        </Select>
      </Field>
    </>
  )
}

function WebhookTriggerFields({
  config,
  onChange,
}: {
  config: WebhookTriggerConfig
  onChange: (config: WebhookTriggerConfig) => void
}) {
  return (
    <>
      <Field label="Webhook path">
        <Input value={config.webhookPath ?? '(assigned on publish)'} readOnly disabled />
      </Field>
      <Field label="Require signature">
        <Select
          value={config.requireSignature ? 'true' : 'false'}
          onChange={(e) =>
            onChange({ ...config, requireSignature: e.target.value === 'true' })
          }
        >
          <option value="true">Required</option>
          <option value="false">Not required</option>
        </Select>
      </Field>
    </>
  )
}

function TransformDataFields({
  config,
  onChange,
}: {
  config: TransformDataConfig
  onChange: (config: TransformDataConfig) => void
}) {
  const modes: TransformMode[] = ['template', 'jsonata']
  return (
    <>
      <Field label="Mode">
        <Select
          value={config.mode}
          onChange={(e) => onChange({ ...config, mode: e.target.value as TransformMode })}
        >
          {modes.map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Expression">
        <Textarea
          rows={4}
          value={config.expression}
          onChange={(e) => onChange({ ...config, expression: e.target.value })}
          placeholder="{{ previous.body }}"
        />
      </Field>
    </>
  )
}

function DelayFields({
  config,
  onChange,
}: {
  config: DelayConfig
  onChange: (config: DelayConfig) => void
}) {
  return (
    <Field label="Duration (seconds)">
      <Input
        type="number"
        min={0}
        value={config.durationSeconds}
        onChange={(e) =>
          onChange({ ...config, durationSeconds: Number(e.target.value) })
        }
      />
    </Field>
  )
}

export function ConfigPanel() {
  const selectedNodeId = useWorkflowEditorStore((s) => s.selectedNodeId)
  const nodes = useWorkflowEditorStore((s) => s.nodes)
  const updateNodeConfig = useWorkflowEditorStore((s) => s.updateNodeConfig)
  const updateNodeName = useWorkflowEditorStore((s) => s.updateNodeName)
  const removeNode = useWorkflowEditorStore((s) => s.removeNode)
  const selectNode = useWorkflowEditorStore((s) => s.selectNode)

  const selectedNode = nodes.find((n) => n.id === selectedNodeId)

  if (!selectedNode) {
    return (
      <aside className="flex h-full w-80 shrink-0 flex-col border-l bg-background">
        <div className="flex h-full items-center justify-center p-6 text-center text-sm text-muted-foreground">
          Select a node to configure it
        </div>
      </aside>
    )
  }

  const metadata = NODE_TYPE_METADATA[selectedNode.data.nodeType]

  return (
    <aside className="flex h-full w-80 shrink-0 flex-col border-l bg-background">
      <div className="flex items-center justify-between border-b px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold">Node Settings</h2>
          <Badge variant="secondary" className="mt-1">
            {metadata.label}
          </Badge>
        </div>
        <Button
          size="icon"
          variant="ghost"
          onClick={() => selectNode(null)}
          aria-label="Close panel"
        >
          <X className="h-4 w-4" />
        </Button>
      </div>

      <div className="flex-1 overflow-y-auto p-4">
        <div className="flex flex-col gap-4">
          <Field label="Name">
            <Input
              value={selectedNode.data.name}
              onChange={(e) => updateNodeName(selectedNode.id, e.target.value)}
            />
          </Field>

          <Separator />

          {selectedNode.data.nodeType === 'manual_trigger' && (
            <ManualTriggerFields
              config={selectedNode.data.config as ManualTriggerConfig}
              onChange={(c) => updateNodeConfig(selectedNode.id, c)}
            />
          )}
          {selectedNode.data.nodeType === 'schedule_trigger' && (
            <ScheduleTriggerFields
              config={selectedNode.data.config as ScheduleTriggerConfig}
              onChange={(c) => updateNodeConfig(selectedNode.id, c)}
            />
          )}
          {selectedNode.data.nodeType === 'webhook_trigger' && (
            <WebhookTriggerFields
              config={selectedNode.data.config as WebhookTriggerConfig}
              onChange={(c) => updateNodeConfig(selectedNode.id, c)}
            />
          )}
          {selectedNode.data.nodeType === 'ai_agent' && (
            <AIAgentFields
              config={selectedNode.data.config as AIAgentConfig}
              onChange={(c) => updateNodeConfig(selectedNode.id, c)}
            />
          )}
          {selectedNode.data.nodeType === 'api_request' && (
            <ApiRequestFields
              config={selectedNode.data.config as ApiRequestConfig}
              onChange={(c) => updateNodeConfig(selectedNode.id, c)}
            />
          )}
          {selectedNode.data.nodeType === 'condition' && (
            <ConditionFields
              config={selectedNode.data.config as ConditionConfig}
              onChange={(c) => updateNodeConfig(selectedNode.id, c)}
            />
          )}
          {selectedNode.data.nodeType === 'transform_data' && (
            <TransformDataFields
              config={selectedNode.data.config as TransformDataConfig}
              onChange={(c) => updateNodeConfig(selectedNode.id, c)}
            />
          )}
          {selectedNode.data.nodeType === 'delay' && (
            <DelayFields
              config={selectedNode.data.config as DelayConfig}
              onChange={(c) => updateNodeConfig(selectedNode.id, c)}
            />
          )}
          {selectedNode.data.nodeType === 'human_approval' && (
            <HumanApprovalFields
              config={selectedNode.data.config as HumanApprovalConfig}
              onChange={(c) => updateNodeConfig(selectedNode.id, c)}
            />
          )}
          {selectedNode.data.nodeType === 'output' && (
            <OutputFields
              config={selectedNode.data.config as OutputConfig}
              onChange={(c) => updateNodeConfig(selectedNode.id, c)}
            />
          )}
        </div>
      </div>

      <div className="border-t p-4">
        <Button
          variant="destructive"
          size="sm"
          className="w-full"
          onClick={() => removeNode(selectedNode.id)}
        >
          <Trash2 className="h-3.5 w-3.5" />
          Delete node
        </Button>
      </div>
    </aside>
  )
}
