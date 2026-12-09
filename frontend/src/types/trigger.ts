export type TriggerType = 'schedule' | 'webhook' | 'event'
export type TriggerState = 'active' | 'paused' | 'disabled' | 'completed'
export type TriggerAction = 'enable' | 'disable' | 'pause' | 'resume'

export interface WebhookInfo {
  publicId: string
  /** Relative path, e.g. /api/v1/hooks/wh_xxx. Prefix with your API origin. */
  path: string
  hasSecret: boolean
  secretRotatedAt?: string | null
  previousSecretValidUntil?: string | null
  signatureHeader: string
  timestampHeader: string
  secretHeader: string
}

export interface TriggerRead {
  id: string
  workflowId: string
  workflowName?: string | null
  nodeId?: string | null
  /** 'node' = defined by a trigger node in the workflow builder. */
  source: 'node' | 'api'
  type: TriggerType
  name: string
  state: TriggerState
  disabledReason?: string | null
  config: Record<string, unknown>
  nextRunAt?: string | null
  lastRunAt?: string | null
  lastRunStatus?: string | null
  lastExecutionId?: string | null
  runCount: number
  consecutiveFailures: number
  webhook?: WebhookInfo | null
  createdAt: string
  updatedAt: string
}

/** Returned only by create (webhook) and rotate-secret; `secret` is shown once. */
export interface TriggerWithSecret extends TriggerRead {
  secret?: string | null
}

export interface TriggerRunRead {
  id: string
  triggerId: string
  idempotencyKey: string
  scheduledFor?: string | null
  status: string
  executionId?: string | null
  executionStatus?: string | null
  error?: string | null
  detail: Record<string, unknown>
  createdAt: string
}

export interface WebhookDeliveryRead {
  id: string
  triggerId: string
  receivedAt: string
  method: string
  outcome: string
  statusCode: number
  idempotencyKey?: string | null
  sourceIp?: string | null
  headers: Record<string, string>
  bodySize: number
  payloadPreview?: string | null
  executionId?: string | null
  error?: string | null
}

export interface EventTypeRead {
  type: string
  description: string
  source: string
  filterableFields: string[]
  payloadSchema: Record<string, unknown>
}

export interface SchedulePreview {
  timezone: string
  runs: { utc: string; local: string }[]
}

export interface TriggerCreatePayload {
  workflowId: string
  type: TriggerType
  name: string
  config: Record<string, unknown>
}
