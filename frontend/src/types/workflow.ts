/**
 * Versioned workflow definition format.
 *
 * This is the canonical, persisted representation of a workflow. It is
 * intentionally decoupled from @xyflow/react's internal Node/Edge types so
 * that the on-disk/DB format can evolve independently of the editor
 * library. Adapters in `features/workflows/rf-adapter.ts` convert between
 * this format and React Flow's runtime representation.
 */

export const WORKFLOW_SCHEMA_VERSION = 1 as const

export const NODE_TYPES = [
  'manual_trigger',
  'schedule_trigger',
  'webhook_trigger',
  'ai_agent',
  'api_request',
  'condition',
  'transform_data',
  'delay',
  'human_approval',
  'output',
] as const

export type WorkflowNodeType = (typeof NODE_TYPES)[number]

export interface XYPosition {
  x: number
  y: number
}

/** Describes a single value a node reads in, either from another node's
 * output or as a literal configured by the user. */
export type InputMappingValue =
  | { kind: 'reference'; fromNodeId: string; outputKey: string }
  | { kind: 'literal'; value: unknown }

export type InputMapping = Record<string, InputMappingValue>

/** Node-type-specific configuration payloads. Kept as a discriminated
 * union keyed by `type` so the config shape is known at every call site. */
export interface ManualTriggerConfig {
  description?: string
}

export type ScheduleType = 'once' | 'interval' | 'cron'

/** Keys are the backend's `schedule_trigger` config contract
 * (backend/app/services/trigger_config.py) -- camelCase on purpose. */
export interface ScheduleTriggerConfig {
  scheduleType: ScheduleType
  /** 5-field cron expression (scheduleType = 'cron'). */
  cronExpression?: string
  /** Seconds between runs (scheduleType = 'interval'); backend minimum applies. */
  intervalSeconds?: number
  /** ISO local date-time in `timezone` (scheduleType = 'once'). */
  runAt?: string
  /** IANA timezone, e.g. "America/New_York". */
  timezone: string
  /** ISO date or date-time; inclusive bounds. */
  startDate?: string
  endDate?: string
  enabled: boolean
  /** Static JSON merged into the execution input. */
  inputData?: Record<string, unknown>
}

export type WebhookAuthMode = 'signature' | 'secret'

/** Keys are the backend's `webhook_trigger` config contract. The public
 * endpoint and secret are server-generated on publish and are never part
 * of the node config. */
export interface WebhookTriggerConfig {
  allowedMethods: HttpMethod[]
  authMode: WebhookAuthMode
  /** JSON Schema (draft 2020-12) the payload must satisfy. */
  payloadSchema?: Record<string, unknown>
  rateLimitPerMinute?: number
  enabled: boolean
}

export interface AIAgentConfig {
  agent_id?: string
  agent_version_number?: number
  model: string
  // Keys intentionally match the backend `ai_agent` executor's
  // `config.get(...)` calls verbatim (see
  // backend/app/engine/node_executors/ai_agent.py) -- node `config` is
  // passed through to the backend as an untyped dict, so the key names
  // here are a real cross-service contract, not just a naming style.
  system_prompt: string
  user_prompt: string
  temperature: number
  maxTokens: number
  tools: string[]
}

export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

export interface ApiRequestConfig {
  method: HttpMethod
  url: string
  headers: Record<string, string>
  body?: string
  timeoutMs: number
}

export const CONDITION_OPERATORS = [
  'equals',
  'not_equals',
  'contains',
  'greater_than',
  'less_than',
] as const
export type ConditionOperator = (typeof CONDITION_OPERATORS)[number]

export interface ConditionConfig {
  /** Dotted path into execution state, e.g.
   * "node_outputs.api_1.status" -- must match the backend's
   * `resolve_path` format (see
   * backend/app/engine/node_executors/condition.py). */
  field: string
  operator: ConditionOperator
  value: string
}

export type TransformMode = 'jsonata' | 'template'

export interface TransformDataConfig {
  mode: TransformMode
  expression: string
}

export interface DelayConfig {
  durationSeconds: number
}

export type ApprovalOnExpire = 'reject' | 'fail'

/** Keys are the backend's `human_approval` config contract
 * (backend/app/engine/approval_config.py) -- camelCase on purpose. */
export interface HumanApprovalConfig {
  /** Request title; may use {{ input.x }} / {{ node_outputs.n.key }}. */
  title?: string
  /** Shown to approvers; same templating as `title`. */
  instructions: string
  /** Role names whose members may decide (e.g. "admin"). */
  approverRoles: string[]
  /** Individual approver user ids. With neither list, anyone holding
   * `approval:decide` may decide. */
  assigneeUserIds?: string[]
  requiredApprovals?: number
  allowSelfApproval?: boolean
  timeoutHours?: number
  /** What happens when the request expires: continue along the rejected
   * path, or fail the execution. */
  onExpire?: ApprovalOnExpire
  /** State paths shown to approvers, e.g. "input.amount". Secrets are masked. */
  contextFields?: string[]
}

export type OutputFormat = 'json' | 'text'

export interface OutputConfig {
  /** Required by the backend `output` executor -- the key under which
   * the extracted value is stored in the execution's final output. */
  output_key: string
  format: OutputFormat
  template?: string
  /** Static literal value, takes precedence over reading an upstream
   * node's output (see backend/app/engine/node_executors/output.py). */
  value?: unknown
}

export type NodeConfigByType = {
  manual_trigger: ManualTriggerConfig
  schedule_trigger: ScheduleTriggerConfig
  webhook_trigger: WebhookTriggerConfig
  ai_agent: AIAgentConfig
  api_request: ApiRequestConfig
  condition: ConditionConfig
  transform_data: TransformDataConfig
  delay: DelayConfig
  human_approval: HumanApprovalConfig
  output: OutputConfig
}

export interface PortDefinition {
  key: string
  label: string
}

export interface WorkflowNodeDefinition<
  T extends WorkflowNodeType = WorkflowNodeType,
> {
  id: string
  type: T
  name: string
  position: XYPosition
  config: NodeConfigByType[T]
  inputMapping: InputMapping
  /** Static, type-derived output ports (not user editable). */
  outputs: PortDefinition[]
}

export type AnyWorkflowNode = {
  [K in WorkflowNodeType]: WorkflowNodeDefinition<K>
}[WorkflowNodeType]

export interface WorkflowEdgeDefinition {
  id: string
  source: string
  /** Handle id on the source node, e.g. "true" / "false" for condition nodes. */
  sourceHandle?: string | null
  target: string
  targetHandle?: string | null
  label?: string
}

export interface WorkflowDefinition {
  schemaVersion: typeof WORKFLOW_SCHEMA_VERSION
  nodes: AnyWorkflowNode[]
  edges: WorkflowEdgeDefinition[]
  variables?: Record<string, unknown>
}

export function createEmptyWorkflowDefinition(): WorkflowDefinition {
  return {
    schemaVersion: WORKFLOW_SCHEMA_VERSION,
    nodes: [],
    edges: [],
    variables: {},
  }
}

export type WorkflowStatus = 'draft' | 'published' | 'archived'

export interface WorkflowSummary {
  id: string
  name: string
  description: string | null
  status: WorkflowStatus
  latestVersion: number
  publishedVersion: number | null
  updatedAt: string
  createdAt: string
}

export interface WorkflowVersionRecord {
  id: string
  workflowId: string
  version: number
  definition: WorkflowDefinition
  status: WorkflowStatus
  createdAt: string
  publishedAt: string | null
}

export interface WorkflowDetail extends WorkflowSummary {
  draft: WorkflowVersionRecord
}

export interface WorkflowVersionSummary {
  id: string
  version: number
  status: WorkflowStatus
  createdAt: string
  publishedAt: string | null
}

export const NODE_TYPE_METADATA: Record<
  WorkflowNodeType,
  { label: string; description: string; outputs: PortDefinition[] }
> = {
  manual_trigger: {
    label: 'Manual Trigger',
    description: 'Starts the workflow when a user runs it manually.',
    outputs: [{ key: 'triggeredAt', label: 'Triggered At' }],
  },
  schedule_trigger: {
    label: 'Schedule Trigger',
    description:
      'Declares a schedule (one-time, interval or cron) that starts this workflow once published.',
    outputs: [{ key: 'triggeredAt', label: 'Triggered At' }],
  },
  webhook_trigger: {
    label: 'Webhook Trigger',
    description:
      'Declares a secured webhook endpoint that starts this workflow once published.',
    outputs: [
      { key: 'payload', label: 'Payload' },
      { key: 'headers', label: 'Headers' },
    ],
  },
  ai_agent: {
    label: 'AI Agent',
    description: 'Invokes an LLM-backed agent with a system prompt and tools.',
    outputs: [
      { key: 'response', label: 'Response' },
      { key: 'tokenUsage', label: 'Token Usage' },
    ],
  },
  api_request: {
    label: 'API Request',
    description: 'Calls an external HTTP API.',
    outputs: [
      { key: 'status', label: 'Status Code' },
      { key: 'body', label: 'Response Body' },
    ],
  },
  condition: {
    label: 'If / Else',
    description: 'Branches the workflow based on a boolean expression.',
    outputs: [
      { key: 'true', label: 'True' },
      { key: 'false', label: 'False' },
    ],
  },
  transform_data: {
    label: 'Transform Data',
    description: 'Reshapes data using a template or JSONata-style expression.',
    outputs: [{ key: 'result', label: 'Result' }],
  },
  delay: {
    label: 'Delay',
    description: 'Pauses the workflow for a fixed duration before continuing.',
    outputs: [{ key: 'resumedAt', label: 'Resumed At' }],
  },
  human_approval: {
    label: 'Human Approval',
    description: 'Pauses execution until an authorized user approves or rejects.',
    outputs: [
      { key: 'approved', label: 'Approved' },
      { key: 'rejected', label: 'Rejected' },
    ],
  },
  output: {
    label: 'Output',
    description: 'Terminal node that produces the workflow result.',
    outputs: [],
  },
}

export function defaultConfigForType<T extends WorkflowNodeType>(
  type: T,
): NodeConfigByType[T] {
  const defaults: NodeConfigByType = {
    manual_trigger: {},
    schedule_trigger: {
      scheduleType: 'cron',
      cronExpression: '0 9 * * *',
      timezone: 'UTC',
      enabled: true,
    },
    webhook_trigger: {
      allowedMethods: ['POST'],
      authMode: 'signature',
      enabled: true,
    },
    ai_agent: {
        agent_id: undefined,
        agent_version_number: undefined,
      model: 'llama3.2:1b',
      system_prompt: '',
      user_prompt: '',
      temperature: 0.2,
      maxTokens: 1024,
      tools: [],
    },
    api_request: {
      method: 'GET',
      url: '',
      headers: {},
      timeoutMs: 10000,
    },
    condition: {
      field: '',
      operator: 'equals',
      value: '',
    },
    transform_data: {
      mode: 'template',
      expression: '',
    },
    delay: {
      durationSeconds: 5,
    },
    human_approval: {
      title: '',
      approverRoles: [],
      instructions: '',
      requiredApprovals: 1,
      allowSelfApproval: true,
      onExpire: 'reject',
      contextFields: [],
    },
    output: {
      output_key: 'result',
      format: 'json',
    },
  }
  return defaults[type]
}
