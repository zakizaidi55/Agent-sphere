import { apiClient } from '@/lib/api-client'
import type {
  ConnectionCreatePayload,
  ConnectionRead,
  ProviderRead,
  ToolCatalog,
  ToolExecutionList,
  ToolRead,
} from '@/types/tools'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

export const toolKeys = {
  catalog: ['tools', 'catalog'] as const,
  detail: (key: string) => ['tools', 'detail', key] as const,
  providers: ['integrations', 'providers'] as const,
  connections: ['integrations', 'connections'] as const,
  executions: (p: unknown) => ['tools', 'executions', p] as const,
}

export function apiErrorMessage(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response
    ?.data?.detail
  if (typeof detail === 'string') return detail
  if (detail) return JSON.stringify(detail)
  return (error as Error)?.message ?? 'Request failed'
}

export function useToolCatalog() {
  return useQuery({
    queryKey: toolKeys.catalog,
    queryFn: async () => (await apiClient.get<ToolCatalog>('/tools')).data,
  })
}

export function useTool(key: string | undefined) {
  return useQuery({
    queryKey: toolKeys.detail(key ?? ''),
    enabled: !!key,
    queryFn: async () => (await apiClient.get<ToolRead>(`/tools/${key}`)).data,
  })
}

export function useProviders() {
  return useQuery({
    queryKey: toolKeys.providers,
    queryFn: async () =>
      (await apiClient.get<{ providers: ProviderRead[] }>('/integrations/providers'))
        .data.providers,
  })
}

export function useConnections() {
  return useQuery({
    queryKey: toolKeys.connections,
    queryFn: async () =>
      (await apiClient.get<{ items: ConnectionRead[] }>('/integrations')).data.items,
  })
}

function useConnectionMutation<TVars, TData>(fn: (v: TVars) => Promise<TData>) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: fn,
    onSuccess: () => qc.invalidateQueries({ queryKey: toolKeys.connections }),
  })
}

export function useCreateConnection() {
  return useConnectionMutation(async (payload: ConnectionCreatePayload) =>
    (await apiClient.post<ConnectionRead>('/integrations', payload)).data,
  )
}

export function useRotateConnection() {
  return useConnectionMutation(
    async (v: { id: string; credentials: Record<string, string> }) =>
      (await apiClient.post<ConnectionRead>(`/integrations/${v.id}/rotate`, {
        credentials: v.credentials,
      })).data,
  )
}

export function useRevokeConnection() {
  return useConnectionMutation(async (id: string) => {
    await apiClient.delete(`/integrations/${id}`)
  })
}

export function useTestConnection() {
  return useConnectionMutation(async (id: string) =>
    (await apiClient.post<{ ok: boolean; message: string }>(`/integrations/${id}/test`)).data,
  )
}

export async function startOAuth(body: {
  provider: string
  name: string
  access: 'read' | 'write'
  scope: 'tenant' | 'user'
}) {
  return (await apiClient.post<{ url: string; state: string }>('/integrations/oauth/start', body))
    .data
}

export async function completeOAuth(body: { code: string; state: string }) {
  return (await apiClient.post<ConnectionRead>('/integrations/oauth/callback', body)).data
}

export interface ToolExecutionParams {
  toolKey?: string
  status?: string
  limit?: number
  offset?: number
}

export function useToolExecutions(params: ToolExecutionParams) {
  return useQuery({
    queryKey: toolKeys.executions(params),
    queryFn: async () =>
      (
        await apiClient.get<ToolExecutionList>('/tool-executions', {
          params: {
            toolKey: params.toolKey || undefined,
            status: params.status || undefined,
            limit: params.limit ?? 25,
            offset: params.offset ?? 0,
          },
        })
      ).data,
  })
}
