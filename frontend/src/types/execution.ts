export type ExecutionStatus =
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'retrying'
  | 'waiting_approval'

export type NodeExecutionStatus =
  | 'pending'
  | 'running'
  | 'completed'
  | 'failed'
  | 'skipped'
  | 'waiting'

export interface NodeExecutionRead {
  id: string
  nodeId: string
  nodeType: string
  status: NodeExecutionStatus
  inputData: Record<string, unknown> | null
  outputData: Record<string, unknown> | null
  errorMessage: string | null
  durationMs: number | null
  startedAt: string | null
  completedAt: string | null
  createdAt: string
}

export interface WorkflowExecutionSummary {
  id: string
  workflowId: string
  workflowVersionId: string
  status: ExecutionStatus
  queueJobId: string | null
  retryCount: number
  maxRetries: number
  timeoutSeconds: number | null
  cancelRequestedAt: string | null
  startedAt: string | null
  completedAt: string | null
  createdAt: string
}

export interface WorkflowExecutionDetail extends WorkflowExecutionSummary {
  workflowName: string
  workflowVersionNumber: number
  inputData: Record<string, unknown>
  outputData: Record<string, unknown> | null
  errorMessage: string | null
  currentNodeId: string | null
  tokenUsage: Record<string, unknown> | null
  estimatedCostUsd: number | null
  nextRetryAt: string | null
  deadLetteredAt: string | null
  workerId: string | null
  metadata: Record<string, unknown>
  nodeExecutions: NodeExecutionRead[]
}

export interface ExecutionEventRead {
  id: number
  executionId: string
  workflowId: string
  workflowVersionId: string
  eventType: string
  status: ExecutionStatus | null
  nodeId: string | null
  nodeType: string | null
  retryCount: number | null
  workerId: string | null
  queueJobId: string | null
  message: string | null
  payload: Record<string, unknown> | null
  createdAt: string
}

export interface ExecutionOverviewRead {
  total: number
  running: number
  completed: number
  failed: number
  queued: number
  retrying: number
  cancelled: number
  recent: WorkflowExecutionSummary[]
}

export interface ExecutionHistoryRead {
  items: WorkflowExecutionSummary[]
  page: number
  pageSize: number
  total: number
}

export interface ValidationIssue {
  code: string
  message: string
  nodeId: string | null
}

export interface WorkflowValidationResult {
  valid: boolean
  errors: ValidationIssue[]
}

export interface WorkflowPublishResult {
  id: string
  workflowId: string
  version: number
  status: string
  publishedAt: string | null
}
