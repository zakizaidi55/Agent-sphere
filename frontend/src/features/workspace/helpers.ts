import { resourceLabel } from '@/lib/quota-events'
import type { ResourceUsage, UsageLevel } from '@/types/workspace'

export function formatLimit(resource: string, value: number | null | undefined): string {
  if (value === null || value === undefined) return 'Unlimited'
  if (resource === 'storage_bytes') return formatBytes(value)
  return value.toLocaleString()
}

export function formatQuantity(resource: string, value: number): string {
  return resource === 'storage_bytes' ? formatBytes(value) : Math.round(value).toLocaleString()
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`
  return `${(n / 1024 ** 3).toFixed(2)} GB`
}

export const GROUPS: { title: string; resources: string[] }[] = [
  { title: 'Workspace resources', resources: ['members', 'agents', 'workflows', 'knowledge_bases', 'documents', 'storage_bytes', 'integrations'] },
  { title: 'Monthly allowance', resources: ['workflow_executions', 'agent_executions', 'llm_tokens', 'embedding_tokens', 'tool_calls', 'kb_documents_processed'] },
  { title: 'Concurrency', resources: ['concurrent_executions'] },
]

export function levelTone(level: UsageLevel): 'success' | 'warning' | 'destructive' | 'secondary' {
  return level === 'exceeded' ? 'destructive' : level === 'critical' || level === 'warning' ? 'warning' : 'success'
}

/** Human warning for a resource at/above a threshold, e.g. "80% of workflow executions this month used". */
export function warningText(r: ResourceUsage): string | null {
  if (r.level === 'ok' || r.percent === null) return null
  const label = resourceLabel(r.resource)
  if (r.level === 'exceeded') return `Limit reached for ${label}: new operations are blocked until usage drops or the plan changes.`
  return `${Math.floor(r.percent)}% of ${label} used (${formatQuantity(r.resource, r.used + r.reserved)} of ${formatLimit(r.resource, r.limit)}).`
}

export function sortWarnings(resources: ResourceUsage[]): ResourceUsage[] {
  const rank: Record<UsageLevel, number> = { exceeded: 0, critical: 1, warning: 2, ok: 3 }
  return resources.filter((r) => r.level !== 'ok').sort((a, b) => rank[a.level] - rank[b.level])
}

export const ROLES = ['owner', 'admin', 'member', 'viewer']
export const canManage = (role: string) => role === 'owner' || role === 'admin'
export const isOwner = (role: string) => role === 'owner'
