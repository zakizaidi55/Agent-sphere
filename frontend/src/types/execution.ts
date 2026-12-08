export type ExecutionStatus =
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'retrying'

export type NodeExecutionStatus =
  | 'pending'
  | 'running'
  | 'completed'
  | 'failed'
  | 'skipped'

export interface NodeExecutionRead {
  id: string
  nodeId: string
  nodeType: string
  status: NodeExecutionStatus
  inputData: Record<string, unknown> | null
  outputData: Record<string, unknown> | null
  errorMessage: string | null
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
  inputData: Record<string, unknown>
  outputData: Record<string, unknown> | null
  errorMessage: string | null
  nextRetryAt: string | null
  deadLetteredAt: string | null
  workerId: string | null
  metadata: Record<string, unknown>
  nodeExecutions: NodeExecutionRead[]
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
