import { apiClient } from '@/lib/api-client'
import type {
  KbChunkRead,
  KbConfig,
  KbDocumentRead,
  KnowledgeBaseRead,
  RetrievalSettings,
  SearchResponse,
} from '@/types/knowledge'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

export const kbKeys = {
  all: ['knowledge'] as const,
  list: ['knowledge', 'list'] as const,
  detail: (id: string) => ['knowledge', 'detail', id] as const,
  docs: (id: string) => ['knowledge', 'docs', id] as const,
  chunks: (id: string, doc: string) => ['knowledge', 'chunks', id, doc] as const,
  config: ['knowledge', 'config'] as const,
}

export function apiErrorMessage(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') {
    const m = (detail as { message?: unknown }).message
    if (typeof m === 'string') return m
    return JSON.stringify(detail)
  }
  return (error as Error)?.message ?? 'Request failed'
}

export function useKbConfig() {
  return useQuery({
    queryKey: kbKeys.config,
    queryFn: async () => (await apiClient.get<KbConfig>('/knowledge-bases/config')).data,
  })
}

export function useKnowledgeBases() {
  return useQuery({
    queryKey: kbKeys.list,
    // dashboard reflects processing progress without a manual refresh
    refetchInterval: (q) =>
      q.state.data?.some((k) => k.status === 'processing') ? 3000 : false,
    queryFn: async () =>
      (await apiClient.get<{ items: KnowledgeBaseRead[] }>('/knowledge-bases')).data.items,
  })
}

export function useKnowledgeBase(id: string | undefined) {
  return useQuery({
    queryKey: kbKeys.detail(id ?? ''),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data?.status === 'processing' ? 3000 : false),
    queryFn: async () => (await apiClient.get<KnowledgeBaseRead>(`/knowledge-bases/${id}`)).data,
  })
}

export function useDocuments(kbId: string | undefined) {
  return useQuery({
    queryKey: kbKeys.docs(kbId ?? ''),
    enabled: !!kbId,
    refetchInterval: (q) =>
      q.state.data?.items.some((d) => d.status === 'pending' || d.status === 'processing')
        ? 2000
        : false,
    queryFn: async () =>
      (
        await apiClient.get<{ items: KbDocumentRead[]; total: number }>(
          `/knowledge-bases/${kbId}/documents`,
          { params: { limit: 200 } },
        )
      ).data,
  })
}

export function useChunks(kbId: string, docId: string | undefined, offset: number) {
  return useQuery({
    queryKey: [...kbKeys.chunks(kbId, docId ?? ''), offset],
    enabled: !!docId,
    queryFn: async () =>
      (
        await apiClient.get<{ items: KbChunkRead[]; total: number }>(
          `/knowledge-bases/${kbId}/documents/${docId}/chunks`,
          { params: { limit: 10, offset } },
        )
      ).data,
  })
}

function useKbMutation<TVars, TData>(fn: (v: TVars) => Promise<TData>) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: fn,
    onSuccess: () => qc.invalidateQueries({ queryKey: kbKeys.all }),
  })
}

export const useCreateKb = () =>
  useKbMutation(async (v: { name: string; description?: string }) =>
    (await apiClient.post<KnowledgeBaseRead>('/knowledge-bases', v)).data,
  )

export const useUpdateKb = () =>
  useKbMutation(
    async (v: {
      id: string
      name?: string
      description?: string
      enabled?: boolean
      retrievalSettings?: RetrievalSettings
    }) => {
      const { id, ...body } = v
      return (await apiClient.patch<KnowledgeBaseRead>(`/knowledge-bases/${id}`, body)).data
    },
  )

export const useDeleteKb = () =>
  useKbMutation(async (id: string) => {
    await apiClient.delete(`/knowledge-bases/${id}`)
  })

export const useUploadDocument = () =>
  useKbMutation(async (v: { kbId: string; file: File }) => {
    const form = new FormData()
    form.append('file', v.file)
    return (
      await apiClient.post<KbDocumentRead>(`/knowledge-bases/${v.kbId}/documents`, form, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
    ).data
  })

export const useReprocessDocument = () =>
  useKbMutation(async (v: { kbId: string; docId: string }) =>
    (await apiClient.post<KbDocumentRead>(`/knowledge-bases/${v.kbId}/documents/${v.docId}/reprocess`)).data,
  )

export const useDeleteDocument = () =>
  useKbMutation(async (v: { kbId: string; docId: string }) => {
    await apiClient.delete(`/knowledge-bases/${v.kbId}/documents/${v.docId}`)
  })

export function useSearchKb() {
  return useMutation({
    mutationFn: async (v: { kbId: string; query: string; topK?: number; similarityThreshold?: number }) => {
      const { kbId, ...body } = v
      return (await apiClient.post<SearchResponse>(`/knowledge-bases/${kbId}/search`, body)).data
    },
  })
}
