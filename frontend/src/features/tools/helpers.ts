import type {
  AgentToolDraft,
  ProviderAuthType,
  ToolRead,
} from '@/types/tools'

export function parseList(raw: string): string[] {
  return raw
    .split(/[\n,]/)
    .map((s) => s.trim())
    .filter(Boolean)
}

export function formatList(value: unknown): string {
  return Array.isArray(value) ? value.join(', ') : ''
}

/** Settings keys a tool exposes as list-of-string inputs. */
export function listSettingKeys(tool: ToolRead): string[] {
  const props = tool.settingsSchema?.properties ?? {}
  return Object.entries(props)
    .filter(([, v]) => v.type === 'array')
    .map(([k]) => k)
}

export function boolSettingKeys(tool: ToolRead): string[] {
  const props = tool.settingsSchema?.properties ?? {}
  return Object.entries(props)
    .filter(([, v]) => v.type === 'boolean')
    .map(([k]) => k)
}

export function newToolDraft(tool: ToolRead): AgentToolDraft {
  return {
    toolKey: tool.key,
    access: 'read_only',
    connectionId: '',
    settings: {},
    approvalMode: '',
    approverRoles: '',
    maxCalls: '',
    timeoutSeconds: '',
  }
}

/** Builds the API payload (`tools[]`) from the editor drafts. */
export function buildToolPayload(drafts: AgentToolDraft[], tools: ToolRead[]) {
  return drafts.map((d) => {
    const tool = tools.find((t) => t.key === d.toolKey)
    const configuration: Record<string, unknown> = {}
    if (d.connectionId) configuration.connectionId = d.connectionId

    const settings: Record<string, unknown> = {}
    for (const [key, raw] of Object.entries(d.settings)) {
      if (tool && listSettingKeys(tool).includes(key)) {
        const list = parseList(raw)
        if (list.length) settings[key] = list
      } else if (raw === 'true') {
        settings[key] = true
      }
    }
    if (Object.keys(settings).length) configuration.settings = settings

    if (d.approvalMode) {
      const approval: Record<string, unknown> = { mode: d.approvalMode }
      const roles = parseList(d.approverRoles)
      if (roles.length) approval.approverRoles = roles
      configuration.approval = approval
    }
    const limits: Record<string, number> = {}
    if (d.maxCalls) limits.maxCalls = Number(d.maxCalls)
    if (d.timeoutSeconds) limits.timeoutSeconds = Number(d.timeoutSeconds)
    if (Object.keys(limits).length) configuration.limits = limits

    return {
      tool_key: d.toolKey,
      permissions: d.access === 'read_write' ? ['read', 'write'] : ['read'],
      configuration,
    }
  })
}

const SECRET_LABELS: Record<string, string> = {
  token: 'Token',
  api_key: 'API key',
  password: 'Password',
  value: 'Secret value',
  access_token: 'Access token',
  refresh_token: 'Refresh token',
}

export function fieldLabel(field: string): string {
  return (
    SECRET_LABELS[field] ??
    field.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase())
  )
}

export function isSecretField(authType: ProviderAuthType, field: string): boolean {
  return authType.secretFields.includes(field)
}

/** Drops empty optional fields so they are not sent as empty strings. */
export function buildCredentials(values: Record<string, string>): Record<string, string> {
  return Object.fromEntries(
    Object.entries(values).filter(([, v]) => v.trim() !== ''),
  )
}

export type Tone = 'success' | 'warning' | 'destructive' | 'secondary' | 'outline'

export function statusTone(status: string): Tone {
  if (status === 'succeeded' || status === 'active') return 'success'
  if (status === 'failed' || status === 'timeout' || status === 'error') return 'destructive'
  if (status === 'denied' || status === 'rejected' || status === 'revoked') return 'secondary'
  if (status === 'awaiting_approval') return 'warning'
  return 'outline'
}
