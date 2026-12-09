export type ApprovalStatus = 'pending' | 'approved' | 'rejected' | 'cancelled' | 'expired'
export type ApprovalScope = 'inbox' | 'assigned' | 'group' | 'history' | 'all'

export interface UserRef {
  id: string
  email?: string | null
  name?: string | null
}

export interface ApprovalSummary {
  id: string
  workflowId: string
  workflowName?: string | null
  executionId: string
  nodeId: string
  title: string
  description?: string | null
  status: ApprovalStatus
  requestedBy?: UserRef | null
  assignedUserIds: string[]
  assignedRoles: string[]
  requiredApprovals: number
  approvalsReceived: number
  allowSelfApproval: boolean
  dueAt?: string | null
  createdAt: string
  decidedAt?: string | null
  decidedBy?: UserRef | null
  decisionComment?: string | null
  canDecide: boolean
  canCancel: boolean
  blockedReason?: string | null
}

export interface ApprovalEventRead {
  id: string
  eventType: string
  user?: UserRef | null
  comment?: string | null
  data: Record<string, unknown>
  createdAt: string
}

export interface ApprovalDetail extends ApprovalSummary {
  context: Record<string, unknown>
  onExpire: string
  executionStatus?: string | null
  events: ApprovalEventRead[]
}

export interface ApprovalList {
  items: ApprovalSummary[]
  total: number
}

export interface ApprovalActionResult {
  approval: ApprovalSummary
  final: boolean
}

export interface NotificationRead {
  id: string
  type: string
  title: string
  body?: string | null
  link?: string | null
  data: Record<string, unknown>
  readAt?: string | null
  createdAt: string
}

export interface NotificationList {
  items: NotificationRead[]
  unread: number
}
