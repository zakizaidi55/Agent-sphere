import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { apiClient } from '@/lib/api-client'
import { KnowledgeDetailPage } from '@/pages/KnowledgeDetailPage'
import { KnowledgePage } from '@/pages/KnowledgePage'
import { AgentKnowledgeEditor } from '@/features/knowledge/AgentKnowledgeEditor'
import type { AgentKbDraft } from '@/types/knowledge'
import { useState } from 'react'

vi.mock('@/lib/api-client', () => ({
  apiClient: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}))
const get = vi.mocked(apiClient.get)
const post = vi.mocked(apiClient.post)
const patch = vi.mocked(apiClient.patch)

const kb = {
  id: 'kb1', name: 'Handbook', description: 'HR docs', enabled: true, retrievalSettings: { topK: 4 },
  createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z', status: 'partial', documentCount: 3,
  readyCount: 1, pendingCount: 1, processingCount: 0, failedCount: 1, chunkCount: 12, storageBytes: 3 * 1024 * 1024,
  lastProcessedAt: '2026-01-02T00:00:00Z', assignedAgents: [{ agentId: 'a1', name: 'Support bot', versions: 2 }],
}
const docs = [
  { id: 'd1', knowledgeBaseId: 'kb1', filename: 'policy.pdf', extension: '.pdf', mimeType: 'application/pdf', sizeBytes: 2048,
    status: 'ready', errorCode: null, errorMessage: null, pageCount: 4, chunkCount: 12, charCount: 9000,
    embeddingModel: 'nomic-embed-text', attempts: 1, createdAt: '2026-01-01T00:00:00Z', processedAt: '2026-01-01T00:01:00Z' },
  { id: 'd2', knowledgeBaseId: 'kb1', filename: 'scan.pdf', extension: '.pdf', mimeType: 'application/pdf', sizeBytes: 4096,
    status: 'failed', errorCode: 'no_extractable_text', errorMessage: 'No extractable text found. OCR is not supported.',
    pageCount: null, chunkCount: 0, charCount: 0, embeddingModel: null, attempts: 1, createdAt: '2026-01-01T00:00:00Z', processedAt: null },
  { id: 'd3', knowledgeBaseId: 'kb1', filename: 'new.txt', extension: '.txt', mimeType: 'text/plain', sizeBytes: 100,
    status: 'pending', errorCode: null, errorMessage: null, pageCount: null, chunkCount: 0, charCount: 0,
    embeddingModel: null, attempts: 0, createdAt: '2026-01-01T00:00:00Z', processedAt: null },
]
const config = {
  embedding: { provider: 'ollama', model: 'nomic-embed-text', dimensions: 768, configured: true, error: null },
  supportedExtensions: ['.pdf', '.docx', '.txt'], maxFileBytes: 20 * 1024 * 1024, maxDocumentsPerKnowledgeBase: 500,
  ocr: { supported: false, note: 'Scanned/image-only PDFs cannot be indexed (no OCR).' },
  defaults: { chunkStrategy: 'recursive', chunkSize: 1000, chunkOverlap: 150, topK: 5, similarityThreshold: 0.3, rerank: 'none' },
  maxTopK: 20,
}

function routes(extra: Record<string, unknown> = {}) {
  get.mockImplementation(async (url: string) => {
    if (url in extra) return { data: extra[url] }
    if (url === '/knowledge-bases') return { data: { items: [kb] } }
    if (url === '/knowledge-bases/config') return { data: config }
    if (url === '/knowledge-bases/kb1') return { data: kb }
    if (url === '/knowledge-bases/kb1/documents') return { data: { items: docs, total: 3 } }
    if (url.endsWith('/chunks')) return { data: { total: 1, items: [{ id: 'c1', chunkIndex: 0, content: 'Refunds within 30 days', pageStart: 2, pageEnd: 2, section: null, charCount: 22, embeddingModel: 'm' }] } }
    throw new Error(`unexpected GET ${url}`)
  })
}

function wrap(ui: React.ReactNode, path = '/') {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  )
}
const detail = () =>
  wrap(
    <Routes>
      <Route path="/knowledge/:kbId" element={<KnowledgeDetailPage />} />
      <Route path="/knowledge" element={<div>list page</div>} />
    </Routes>,
    '/knowledge/kb1',
  )

describe('KnowledgePage (dashboard)', () => {
  beforeEach(() => { get.mockReset(); post.mockReset(); patch.mockReset() })

  it('shows real counts, status and storage from the backend', async () => {
    routes()
    wrap(<KnowledgePage />)
    const card = (await screen.findByLabelText('Open Handbook')).closest('a')!
    expect(within(card).getByText('partial')).toBeTruthy()
    expect(within(card).getByText('3')).toBeTruthy() // documents
    expect(within(card).getByText('12')).toBeTruthy() // chunks
    expect(within(card).getByText('3.0 MB')).toBeTruthy()
    expect(within(card).getByText(/1 document\(s\) failed/)).toBeTruthy()
  })

  it('shows an empty state and an embeddings-not-configured warning', async () => {
    routes({
      '/knowledge-bases': { items: [] },
      '/knowledge-bases/config': { ...config, embedding: { ...config.embedding, configured: false, error: 'OPENAI_API_KEY is not configured' } },
    })
    wrap(<KnowledgePage />)
    expect(await screen.findByText(/No knowledge bases yet/)).toBeTruthy()
    expect((await screen.findByRole('alert')).textContent).toContain('OPENAI_API_KEY is not configured')
  })

  it('creates a knowledge base and reports API errors', async () => {
    routes({ '/knowledge-bases': { items: [] } })
    post.mockRejectedValueOnce({ response: { data: { detail: 'A knowledge base with this name already exists' } } })
    wrap(<KnowledgePage />)
    fireEvent.click(await screen.findByRole('button', { name: /New knowledge base/ }))
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Dup' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    expect((await screen.findByText(/already exists/)).textContent).toBeTruthy()
    expect(post).toHaveBeenCalledWith('/knowledge-bases', { name: 'Dup', description: undefined })
  })
})

describe('KnowledgeDetailPage', () => {
  beforeEach(() => { get.mockReset(); post.mockReset(); patch.mockReset(); vi.mocked(apiClient.delete).mockReset() })

  it('lists documents with status, extraction errors and chunk info', async () => {
    routes()
    detail()
    expect(await screen.findByText('policy.pdf')).toBeTruthy()
    const failed = screen.getByText('scan.pdf').closest('tr')!
    expect(within(failed).getByTestId('doc-error').textContent).toContain('no_extractable_text')
    expect(within(failed).getByTestId('doc-error').textContent).toContain('OCR')
    expect(within(screen.getByText('new.txt').closest('tr')!).getByText('pending')).toBeTruthy()
    expect(screen.getByText(/no OCR/)).toBeTruthy()
    fireEvent.click(within(screen.getByText('policy.pdf').closest('tr')!).getByRole('button', { name: 'Chunks' }))
    expect(await screen.findByText('Refunds within 30 days')).toBeTruthy()
    expect(screen.getByText(/page 2/)).toBeTruthy()
  })

  it('uploads files through the API and surfaces per-file errors', async () => {
    routes()
    post.mockResolvedValueOnce({ data: docs[0] }).mockRejectedValueOnce({ response: { data: { detail: "Unsupported file type '.exe'" } } })
    detail()
    await screen.findByText('policy.pdf')
    const input = screen.getByLabelText('Upload files') as HTMLInputElement
    const good = new File(['hello'], 'good.txt', { type: 'text/plain' })
    const bad = new File(['MZ'], 'bad.exe', { type: 'application/octet-stream' })
    fireEvent.change(input, { target: { files: [good, bad] } })
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2))
    expect(post.mock.calls[0][0]).toBe('/knowledge-bases/kb1/documents')
    expect(post.mock.calls[0][1]).toBeInstanceOf(FormData)
    expect((await screen.findByText(/bad.exe: Unsupported file type/)).textContent).toBeTruthy()
  })

  it('reprocesses and deletes (with confirmation) documents', async () => {
    routes()
    post.mockResolvedValue({ data: docs[1] })
    vi.mocked(apiClient.delete).mockResolvedValue({ data: null })
    detail()
    await screen.findByText('scan.pdf')
    fireEvent.click(screen.getByLabelText('Reprocess scan.pdf'))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/knowledge-bases/kb1/documents/d2/reprocess'))
    fireEvent.click(screen.getByLabelText('Delete scan.pdf'))
    expect(await screen.findByText(/chunks and vectors are removed/)).toBeTruthy()
    expect(apiClient.delete).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Delete document' }))
    await waitFor(() => expect(apiClient.delete).toHaveBeenCalledWith('/knowledge-bases/kb1/documents/d2'))
  })

  it('validates and saves retrieval settings, warning when chunking changes', async () => {
    routes()
    patch.mockResolvedValue({ data: { ...kb, reprocessRecommended: true } })
    detail()
    fireEvent.click(await screen.findByRole('tab', { name: 'Retrieval settings' }))
    fireEvent.change(screen.getByLabelText('Top-K results'), { target: { value: '99' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }))
    expect(await screen.findByText(/Whole number between 1 and 20/)).toBeTruthy()
    expect(patch).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Top-K results'), { target: { value: '6' } })
    fireEvent.change(screen.getByLabelText(/Chunk size/), { target: { value: '600' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('/knowledge-bases/kb1', { retrievalSettings: { topK: 6, chunkSize: 600 } }))
    expect((await screen.findByRole('status')).textContent).toContain('reprocess existing documents')
  })

  it('test search shows citations, pages and scores, and an honest empty state', async () => {
    routes()
    post
      .mockResolvedValueOnce({ data: { query: 'refund', threshold: 0.3, topK: 4, embeddingModel: 'm', enabled: true, results: [
        { citation: 'S1', chunkId: 'c1', documentId: 'd1', filename: 'policy.pdf', page: '2', section: null, score: 0.8123, text: 'Refunds within 30 days' }] } })
      .mockResolvedValueOnce({ data: { query: 'xyz', threshold: 0.3, topK: 4, embeddingModel: 'm', enabled: true, results: [] } })
    detail()
    fireEvent.click(await screen.findByRole('tab', { name: 'Test search' }))
    fireEvent.change(screen.getByLabelText('Search query'), { target: { value: 'refund' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('[S1]')).toBeTruthy()
    expect(screen.getByText('policy.pdf')).toBeTruthy()
    expect(screen.getByText('p. 2')).toBeTruthy()
    expect(screen.getByText(/score 0.812/)).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Search query'), { target: { value: 'xyz' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect((await screen.findByTestId('no-results')).textContent).toContain('does not contain')
  })

  it('usage tab shows real totals and assigned agents', async () => {
    routes()
    detail()
    fireEvent.click(await screen.findByRole('tab', { name: 'Usage' }))
    expect(await screen.findByText('Support bot')).toBeTruthy()
    expect(screen.getByText(/nomic-embed-text · 768 dimensions/)).toBeTruthy()
    expect(screen.getAllByText('3.0 MB').length).toBeGreaterThan(0)
  })

  it('deleting the knowledge base requires confirmation', async () => {
    routes()
    vi.mocked(apiClient.delete).mockResolvedValue({ data: null })
    detail()
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    expect(await screen.findByText(/permanently deleted/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Delete knowledge base' }))
    await waitFor(() => expect(apiClient.delete).toHaveBeenCalledWith('/knowledge-bases/kb1'))
    expect(await screen.findByText('list page')).toBeTruthy()
  })
})

describe('AgentKnowledgeEditor', () => {
  it('selects knowledge bases with retrieval overrides', async () => {
    routes({ '/knowledge-bases': { items: [kb, { ...kb, id: 'kb2', name: 'Legal', enabled: false }] } })
    let drafts: AgentKbDraft[] = []
    function Harness() {
      const [v, setV] = useState<AgentKbDraft[]>([])
      drafts = v
      return <AgentKnowledgeEditor value={v} onChange={setV} autoRetrieve onAutoRetrieveChange={() => {}} />
    }
    wrap(<Harness />)
    fireEvent.click(await screen.findByLabelText('Use Handbook'))
    fireEvent.change(screen.getByLabelText('Top-K (override)'), { target: { value: '3' } })
    expect(drafts).toEqual([{ knowledgeBaseId: 'kb1', topK: '3', similarityThreshold: '' }])
    expect(screen.getByText('disabled')).toBeTruthy()
    expect(screen.getByText(/Always search before answering/)).toBeTruthy()
    fireEvent.click(screen.getByLabelText('Use Handbook'))
    expect(drafts).toEqual([])
  })
})
