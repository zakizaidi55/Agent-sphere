import { apiClient } from '@/lib/api-client'
import type {
  AgentVersionConfig,
  AgentCreatePayload,
  AgentDetail,
  AgentExecutionRead,
  AgentRead,
  AgentTestPayload,
  AgentVersionRead,
} from '@/types/agent'
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationOptions,
} from '@tanstack/react-query'

export const agentKeys = {
  all: ['agents'] as const,
  list: () => [...agentKeys.all, 'list'] as const,
  detail: (id: string) => [...agentKeys.all, 'detail', id] as const,
  versions: (id: string) => [...agentKeys.all, 'versions', id] as const,
  executions: (id: string) => [...agentKeys.all, 'executions', id] as const,
}

export async function listAgents(): Promise<AgentRead[]> {
  const { data } = await apiClient.get<AgentRead[]>('/agents')
  return data
}

export async function getAgent(agentId: string): Promise<AgentDetail> {
  const { data } = await apiClient.get<AgentDetail>(`/agents/${agentId}`)
  return data
}

export async function createAgent(payload: AgentCreatePayload): Promise<AgentDetail> {
  const { data } = await apiClient.post<AgentDetail>('/agents', payload)
  return data
}

export async function updateAgent(
  agentId: string,
  payload: Partial<{ name: string; description: string; status: string }>,
): Promise<AgentRead> {
  const { data } = await apiClient.patch<AgentRead>(`/agents/${agentId}`, payload)
  return data
}

export async function deleteAgent(agentId: string): Promise<void> {
  await apiClient.delete(`/agents/${agentId}`)
}

export async function publishAgent(agentId: string): Promise<{ version: AgentVersionRead }> {
  const { data } = await apiClient.post<{ version: AgentVersionRead }>(`/agents/${agentId}/publish`)
  return data
}

export async function listAgentVersions(agentId: string): Promise<AgentVersionRead[]> {
  const { data } = await apiClient.get<AgentVersionRead[]>(`/agents/${agentId}/versions`)
  return data
}

export async function listAgentExecutions(agentId: string): Promise<AgentExecutionRead[]> {
  const { data } = await apiClient.get<AgentExecutionRead[]>(`/agents/${agentId}/executions`)
  return data
}

export async function testAgent(
  agentId: string,
  payload: AgentTestPayload,
): Promise<{ execution: AgentExecutionRead }> {
  const { data } = await apiClient.post<{ execution: AgentExecutionRead }>(
    `/agents/${agentId}/test`,
    payload,
  )
  return data
}

export function useAgents() {
  return useQuery({ queryKey: agentKeys.list(), queryFn: listAgents })
}

export function useAgent(agentId: string | undefined) {
  return useQuery({
    queryKey: agentKeys.detail(agentId ?? ''),
    queryFn: () => getAgent(agentId as string),
    enabled: Boolean(agentId),
  })
}

export function useCreateAgent(
  options?: UseMutationOptions<AgentDetail, Error, AgentCreatePayload>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: createAgent,
    ...options,
    onSuccess: (data, variables, context, mutation) => {
      queryClient.invalidateQueries({ queryKey: agentKeys.list() })
      options?.onSuccess?.(data, variables, context, mutation)
    },
  })
}

export function useUpdateAgent(
  options?: UseMutationOptions<AgentRead, Error, { agentId: string; payload: Partial<{ name: string; description: string; status: string }> }>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ agentId, payload }) => updateAgent(agentId, payload),
    ...options,
    onSuccess: (data, variables, context, mutation) => {
      queryClient.setQueryData(agentKeys.detail(variables.agentId), (prev: AgentDetail | undefined) =>
        prev ? { ...prev, agent: data } : prev,
      )
      queryClient.invalidateQueries({ queryKey: agentKeys.list() })
      options?.onSuccess?.(data, variables, context, mutation)
    },
  })
}

export function useDeleteAgent(
  options?: UseMutationOptions<void, Error, string>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: deleteAgent,
    ...options,
    onSuccess: (data, agentId, context, mutation) => {
      queryClient.invalidateQueries({ queryKey: agentKeys.list() })
      queryClient.removeQueries({ queryKey: agentKeys.detail(agentId) })
      options?.onSuccess?.(data, agentId, context, mutation)
    },
  })
}

export function usePublishAgent(
  options?: UseMutationOptions<{ version: AgentVersionRead }, Error, string>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: publishAgent,
    ...options,
    onSuccess: (data, agentId, context, mutation) => {
      queryClient.invalidateQueries({ queryKey: agentKeys.detail(agentId) })
      queryClient.invalidateQueries({ queryKey: agentKeys.versions(agentId) })
      queryClient.invalidateQueries({ queryKey: agentKeys.list() })
      options?.onSuccess?.(data, agentId, context, mutation)
    },
  })
}

export function useAgentVersions(agentId: string | undefined) {
  return useQuery({
    queryKey: agentKeys.versions(agentId ?? ''),
    queryFn: () => listAgentVersions(agentId as string),
    enabled: Boolean(agentId),
  })
}

export function useAgentExecutions(agentId: string | undefined) {
  return useQuery({
    queryKey: agentKeys.executions(agentId ?? ''),
    queryFn: () => listAgentExecutions(agentId as string),
    enabled: Boolean(agentId),
  })
}

export function useTestAgent(
  options?: UseMutationOptions<{ execution: AgentExecutionRead }, Error, { agentId: string; payload: AgentTestPayload }>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ agentId, payload }) => testAgent(agentId, payload),
    ...options,
    onSuccess: (data, variables, context, mutation) => {
      queryClient.invalidateQueries({ queryKey: agentKeys.executions(variables.agentId) })
      options?.onSuccess?.(data, variables, context, mutation)
    },
  })
}

// ------------------------------------------------------------ versions (Milestone 15)

export async function createAgentVersion(agentId: string, version: AgentVersionConfig): Promise<AgentVersionRead> {
  const { data } = await apiClient.post<AgentVersionRead>(`/agents/${agentId}/versions`, { version })
  return data
}

/** Saving an edit creates a new draft version; published versions stay immutable. */
export function useCreateAgentVersion(
  options?: UseMutationOptions<AgentVersionRead, Error, { agentId: string; version: AgentVersionConfig }>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ agentId, version }) => createAgentVersion(agentId, version),
    ...options,
    onSuccess: (data, variables, context, mutation) => {
      queryClient.invalidateQueries({ queryKey: agentKeys.detail(variables.agentId) })
      queryClient.invalidateQueries({ queryKey: agentKeys.versions(variables.agentId) })
      queryClient.invalidateQueries({ queryKey: agentKeys.list() })
      options?.onSuccess?.(data, variables, context, mutation)
    },
  })
}

/** Copies an agent's draft configuration (tools and knowledge bases included) into a new agent. */
export function useDuplicateAgent() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (agentId: string) => {
      const source = await getAgent(agentId)
      const { versionToConfig } = await import('@/features/agents/helpers')
      return createAgent({
        name: `Copy of ${source.agent.name}`.slice(0, 255),
        description: source.agent.description ?? undefined,
        version: versionToConfig(source.draft),
      })
    },
    meta: { success: 'Agent duplicated' },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: agentKeys.list() }),
  })
}
