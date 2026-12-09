/** Tiny external store: the API client publishes structured quota/plan rejections here and
 * <QuotaBanner/> renders them, so *every* screen explains a blocked operation consistently. */
export interface QuotaIssue {
  code: 'quota_exceeded' | 'plan_feature_unavailable' | 'workspace_inactive'
  message: string
  resource?: string
  current?: number | null
  limit?: number | null
  requested?: number | null
  reserved?: number | null
  suggestedAction?: string
  feature?: string
  plan?: string
  workspaceStatus?: string
}

const CODES = new Set(['quota_exceeded', 'plan_feature_unavailable', 'workspace_inactive'])
let issue: QuotaIssue | null = null
const listeners = new Set<() => void>()

export function parseQuotaIssue(status: number | undefined, detail: unknown): QuotaIssue | null {
  if (status !== 402 && status !== 423) return null
  if (!detail || typeof detail !== 'object') return null
  const d = detail as Record<string, unknown>
  if (typeof d.code !== 'string' || !CODES.has(d.code)) return null
  return d as unknown as QuotaIssue
}

export function publishQuotaIssue(next: QuotaIssue | null) {
  issue = next
  listeners.forEach((l) => l())
}
export const subscribeQuotaIssue = (cb: () => void) => {
  listeners.add(cb)
  return () => listeners.delete(cb)
}
export const getQuotaIssue = () => issue

const LABELS: Record<string, string> = {
  members: 'workspace members',
  agents: 'AI agents',
  workflows: 'workflows',
  knowledge_bases: 'knowledge bases',
  documents: 'documents',
  storage_bytes: 'document storage',
  integrations: 'integration connections',
  workflow_executions: 'workflow executions this month',
  agent_executions: 'agent executions this month',
  llm_tokens: 'LLM tokens this month',
  embedding_tokens: 'embedding tokens this month',
  tool_calls: 'tool calls this month',
  kb_documents_processed: 'documents processed this month',
  concurrent_executions: 'concurrent executions',
}
export const resourceLabel = (r: string) => LABELS[r] ?? r
