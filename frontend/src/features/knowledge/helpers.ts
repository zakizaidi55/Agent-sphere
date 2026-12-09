import type { AgentKbDraft, DocStatus, KbStatus, RetrievalSettings } from '@/types/knowledge'

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

export type Tone = 'success' | 'warning' | 'destructive' | 'secondary' | 'outline'

export function statusTone(status: KbStatus | DocStatus): Tone {
  switch (status) {
    case 'ready':
      return 'success'
    case 'processing':
    case 'pending':
      return 'warning'
    case 'failed':
    case 'error':
      return 'destructive'
    case 'partial':
      return 'warning'
    default:
      return 'secondary'
  }
}

export const isBusy = (s: string) => s === 'pending' || s === 'processing'

/** Validates the retrieval form; returns settings to send or field errors. */
export function parseRetrievalForm(
  raw: Record<string, string>,
  maxTopK: number,
): { settings?: RetrievalSettings; errors: Record<string, string> } {
  const errors: Record<string, string> = {}
  const num = (k: string) => (raw[k]?.trim() ? Number(raw[k]) : undefined)
  const chunkSize = num('chunkSize')
  const chunkOverlap = num('chunkOverlap')
  const topK = num('topK')
  const similarityThreshold = num('similarityThreshold')
  if (chunkSize !== undefined && !(chunkSize >= 200 && chunkSize <= 4000))
    errors.chunkSize = 'Between 200 and 4000'
  if (chunkOverlap !== undefined) {
    const limit = Math.floor((chunkSize ?? 1000) / 2)
    if (!(chunkOverlap >= 0 && chunkOverlap <= limit)) errors.chunkOverlap = `Between 0 and ${limit}`
  }
  if (topK !== undefined && !(Number.isInteger(topK) && topK >= 1 && topK <= maxTopK))
    errors.topK = `Whole number between 1 and ${maxTopK}`
  if (similarityThreshold !== undefined && !(similarityThreshold >= 0 && similarityThreshold <= 1))
    errors.similarityThreshold = 'Between 0 and 1'
  if (Object.keys(errors).length) return { errors }
  const settings: RetrievalSettings = {}
  if (raw.chunkStrategy) settings.chunkStrategy = raw.chunkStrategy as RetrievalSettings['chunkStrategy']
  if (chunkSize !== undefined) settings.chunkSize = chunkSize
  if (chunkOverlap !== undefined) settings.chunkOverlap = chunkOverlap
  if (topK !== undefined) settings.topK = topK
  if (similarityThreshold !== undefined) settings.similarityThreshold = similarityThreshold
  if (raw.rerank) settings.rerank = raw.rerank as RetrievalSettings['rerank']
  return { settings, errors }
}

/** Agent form -> API payload (`knowledge_bases`). Empty overrides are omitted. */
export function buildKnowledgePayload(drafts: AgentKbDraft[]) {
  return drafts.map((d) => {
    const cfg: Record<string, number> = {}
    if (d.topK.trim()) cfg.topK = Number(d.topK)
    if (d.similarityThreshold.trim()) cfg.similarityThreshold = Number(d.similarityThreshold)
    return { knowledge_base_id: d.knowledgeBaseId, retrieval_configuration: cfg }
  })
}

export function pageLabel(page: string | null): string {
  return page ? `p. ${page}` : ''
}
