export type ToolRisk = 'read' | 'write' | 'destructive'

export interface ToolAvailability {
  status: 'available' | 'requires_connection' | 'unavailable'
  reason: string | null
}

export interface ToolRead {
  key: string
  name: string
  description: string
  category: string
  version: string
  provider: string | null
  risk: ToolRisk
  inputSchema: Record<string, unknown>
  outputSchema: Record<string, unknown> | null
  settingsSchema: { properties?: Record<string, { type?: string; items?: { type?: string } }> }
  requiredPermissions: string[]
  timeoutSeconds: number
  retry: { maxAttempts: number; backoffSeconds: number }
  availability: ToolAvailability
  docs: string
}

export interface ToolCatalog {
  tools: ToolRead[]
  categories: string[]
}

export interface ProviderAuthType {
  authType: string
  fields: string[]
  secretFields: string[]
}

export interface ProviderRead {
  provider: string
  label: string
  authTypes: ProviderAuthType[]
  configFields: string[]
  oauth: { supported: boolean; configured: boolean }
}

export type ConnectionStatus = 'active' | 'error' | 'revoked'

export interface ConnectionRead {
  id: string
  provider: string
  providerLabel: string
  name: string
  authType: string
  scope: 'tenant' | 'user'
  ownerUserId: string | null
  status: ConnectionStatus
  /** Last 4 characters only, e.g. "…a1b2". Secrets are never returned. */
  secretHint: string | null
  config: Record<string, unknown>
  scopes: string[]
  expiresAt: string | null
  lastCheckedAt: string | null
  lastCheckOk: boolean | null
  lastCheckMessage: string | null
  rotatedAt: string | null
  revokedAt: string | null
  createdAt: string
}

export interface ConnectionCreatePayload {
  provider: string
  name: string
  authType: string
  credentials: Record<string, string>
  config: Record<string, unknown>
  scope: 'tenant' | 'user'
}

export interface ToolExecutionRead {
  id: string
  toolKey: string
  toolVersion: string
  status: string
  agentId: string | null
  agentExecutionId: string | null
  workflowExecutionId: string | null
  nodeId: string | null
  stepIndex: number | null
  connectionId: string | null
  approvalId: string | null
  inputMeta: Record<string, unknown>
  outputMeta: Record<string, unknown>
  errorCode: string | null
  error: string | null
  attempts: number
  startedAt: string | null
  completedAt: string | null
  durationMs: number | null
  createdAt: string
}

export interface ToolExecutionList {
  items: ToolExecutionRead[]
  total: number
}

/** Per-agent tool configuration, mirrors the backend `AgentTool.configuration`. */
export interface AgentToolConfiguration {
  connectionId?: string
  settings?: Record<string, unknown>
  approval?: {
    mode?: 'never' | 'always' | 'policy'
    approverRoles?: string[]
    requiredApprovals?: number
    timeoutHours?: number
  }
  limits?: { maxCalls?: number; timeoutSeconds?: number }
}

export interface AgentToolDraft {
  toolKey: string
  access: 'read_only' | 'read_write'
  connectionId: string
  settings: Record<string, string>
  approvalMode: 'never' | 'always' | 'policy' | ''
  approverRoles: string
  maxCalls: string
  timeoutSeconds: string
}
