export type KbStatus = 'empty' | 'processing' | 'ready' | 'partial' | 'error'
export type DocStatus = 'pending' | 'processing' | 'ready' | 'failed'

export interface RetrievalSettings {
  chunkStrategy?: 'recursive' | 'fixed'
  chunkSize?: number
  chunkOverlap?: number
  topK?: number
  similarityThreshold?: number
  rerank?: 'none' | 'lexical'
}

export interface KnowledgeBaseRead {
  id: string
  name: string
  description: string | null
  enabled: boolean
  retrievalSettings: RetrievalSettings
  createdAt: string
  updatedAt: string
  status: KbStatus
  documentCount: number
  readyCount: number
  pendingCount: number
  processingCount: number
  failedCount: number
  chunkCount: number
  storageBytes: number
  lastProcessedAt: string | null
  assignedAgents?: { agentId: string; name: string; versions: number }[]
  reprocessRecommended?: boolean
}

export interface KbDocumentRead {
  id: string
  knowledgeBaseId: string
  filename: string
  extension: string
  mimeType: string
  sizeBytes: number
  status: DocStatus
  errorCode: string | null
  errorMessage: string | null
  pageCount: number | null
  chunkCount: number
  charCount: number
  embeddingModel: string | null
  attempts: number
  createdAt: string
  processedAt: string | null
}

export interface KbChunkRead {
  id: string
  chunkIndex: number
  content: string
  pageStart: number | null
  pageEnd: number | null
  section: string | null
  charCount: number
  embeddingModel: string
}

export interface SearchResult {
  citation: string
  chunkId: string
  documentId: string
  filename: string
  page: string | null
  section: string | null
  score: number
  text: string
}

export interface SearchResponse {
  query: string
  threshold: number
  topK: number
  embeddingModel: string | null
  enabled: boolean
  results: SearchResult[]
}

export interface KbConfig {
  embedding: { provider: string; model: string; dimensions: number; configured: boolean; error: string | null }
  supportedExtensions: string[]
  maxFileBytes: number
  maxDocumentsPerKnowledgeBase: number
  ocr: { supported: boolean; note: string }
  defaults: Required<RetrievalSettings>
  maxTopK: number
}

export interface AgentKbDraft {
  knowledgeBaseId: string
  topK: string
  similarityThreshold: string
}
