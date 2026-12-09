import { apiClient } from '@/lib/api-client'
import type {
  ExecutionEventRead,
  ExecutionHistoryRead,
  ExecutionOverviewRead,
  WorkflowExecutionDetail,
  WorkflowExecutionSummary,
  WorkflowPublishResult,
  WorkflowValidationResult,
} from '@/types/execution'
import type {
  WorkflowDefinition,
  WorkflowDetail,
  WorkflowSummary,
  WorkflowVersionSummary,
} from '@/types/workflow'
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationOptions,
} from '@tanstack/react-query'

export const workflowKeys = {
  all: ['workflows'] as const,
  list: () => [...workflowKeys.all, 'list'] as const,
  detail: (id: string) => [...workflowKeys.all, 'detail', id] as const,
  versions: (id: string) => [...workflowKeys.all, 'versions', id] as const,
}

export const executionKeys = {
  all: ['executions'] as const,
  detail: (id: string) => [...executionKeys.all, 'detail', id] as const,
  overview: (from?: string, to?: string) =>
    [...executionKeys.all, 'overview', from ?? '', to ?? ''] as const,
  history: (params: ExecutionHistoryParams) =>
    [
      ...executionKeys.all,
      'history',
      params.page ?? 1,
      params.pageSize ?? 20,
      params.status ?? '',
      params.workflowId ?? '',
      params.agentId ?? '',
      params.q ?? '',
      params.from ?? '',
      params.to ?? '',
    ] as const,
  events: (executionId: string, afterEventId?: number) =>
    [...executionKeys.all, 'events', executionId, afterEventId ?? 0] as const,
}

export async function listWorkflows(): Promise<WorkflowSummary[]> {
  const { data } = await apiClient.get<WorkflowSummary[]>('/workflows')
  return data
}

export async function getWorkflow(id: string): Promise<WorkflowDetail> {
  const { data } = await apiClient.get<WorkflowDetail>(`/workflows/${id}`)
  return data
}

export interface CreateWorkflowPayload {
  name: string
  description?: string
}

export async function createWorkflow(
  payload: CreateWorkflowPayload,
): Promise<WorkflowDetail> {
  const { data } = await apiClient.post<WorkflowDetail>('/workflows', payload)
  return data
}

export interface SaveDraftPayload {
  workflowId: string
  name: string
  description?: string
  definition: WorkflowDefinition
}

export async function saveDraft(
  payload: SaveDraftPayload,
): Promise<WorkflowDetail> {
  const { workflowId, ...body } = payload
  const { data } = await apiClient.put<WorkflowDetail>(
    `/workflows/${workflowId}/draft`,
    body,
  )
  return data
}

export async function deleteWorkflow(id: string): Promise<void> {
  await apiClient.delete(`/workflows/${id}`)
}

export async function validateWorkflow(
  workflowId: string,
): Promise<WorkflowValidationResult> {
  const { data } = await apiClient.post<WorkflowValidationResult>(
    `/workflows/${workflowId}/validate`,
  )
  return data
}

export async function publishWorkflow(
  workflowId: string,
): Promise<WorkflowPublishResult> {
  const { data } = await apiClient.post<WorkflowPublishResult>(
    `/workflows/${workflowId}/publish`,
  )
  return data
}

export async function executeWorkflow(
  workflowId: string,
  inputData: Record<string, unknown>,
): Promise<WorkflowExecutionSummary> {
  const { data } = await apiClient.post<WorkflowExecutionSummary>(
    `/workflows/${workflowId}/execute`,
    { input_data: inputData },
  )
  return data
}

export async function listWorkflowVersions(
  workflowId: string,
): Promise<WorkflowVersionSummary[]> {
  const { data } = await apiClient.get<WorkflowVersionSummary[]>(
    `/workflows/${workflowId}/versions`,
  )
  return data
}

export async function restoreWorkflowVersion(
  workflowId: string,
  versionNumber: number,
): Promise<WorkflowDetail> {
  const { data } = await apiClient.post<WorkflowDetail>(
    `/workflows/${workflowId}/versions/${versionNumber}/restore`,
  )
  return data
}

export async function getExecution(
  executionId: string,
): Promise<WorkflowExecutionDetail> {
  const { data } = await apiClient.get<WorkflowExecutionDetail>(
    `/executions/${executionId}`,
  )
  return data
}

export async function cancelExecution(
  executionId: string,
): Promise<WorkflowExecutionSummary> {
  const { data } = await apiClient.post<WorkflowExecutionSummary>(
    `/executions/${executionId}/cancel`,
  )
  return data
}

export async function retryExecution(
  executionId: string,
): Promise<WorkflowExecutionSummary> {
  const { data } = await apiClient.post<WorkflowExecutionSummary>(
    `/executions/${executionId}/retry`,
  )
  return data
}

export interface ExecutionOverviewParams {
  from?: string
  to?: string
}

export async function getExecutionOverview(
  params?: ExecutionOverviewParams,
): Promise<ExecutionOverviewRead> {
  const { data } = await apiClient.get<ExecutionOverviewRead>('/executions/overview', {
    params,
  })
  return data
}

export interface ExecutionHistoryParams {
  page?: number
  pageSize?: number
  status?: string
  workflowId?: string
  agentId?: string
  q?: string
  from?: string
  to?: string
}

export async function getExecutionHistory(
  params: ExecutionHistoryParams,
): Promise<ExecutionHistoryRead> {
  const query = {
    page: params.page ?? 1,
    page_size: params.pageSize ?? 20,
    status: params.status,
    workflow_id: params.workflowId,
    agent_id: params.agentId,
    q: params.q,
    from: params.from,
    to: params.to,
  }
  const { data } = await apiClient.get<ExecutionHistoryRead>('/executions/history', {
    params: query,
  })
  return data
}

export async function getExecutionEvents(
  executionId: string,
  afterEventId?: number,
): Promise<ExecutionEventRead[]> {
  const { data } = await apiClient.get<ExecutionEventRead[]>(
    `/executions/${executionId}/events`,
    {
      params: {
        after_event_id: afterEventId,
      },
    },
  )
  return data
}

export function useWorkflows() {
  return useQuery({ queryKey: workflowKeys.list(), queryFn: listWorkflows })
}

export function useWorkflow(id: string | undefined) {
  return useQuery({
    queryKey: workflowKeys.detail(id ?? ''),
    queryFn: () => getWorkflow(id as string),
    enabled: Boolean(id),
  })
}

export function useCreateWorkflow(
  options?: UseMutationOptions<WorkflowDetail, Error, CreateWorkflowPayload>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: createWorkflow,
    ...options,
    onSuccess: (data, variables, context, mutation) => {
      queryClient.invalidateQueries({ queryKey: workflowKeys.list() })
      options?.onSuccess?.(data, variables, context, mutation)
    },
  })
}

export function useSaveDraft(
  options?: UseMutationOptions<WorkflowDetail, Error, SaveDraftPayload>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: saveDraft,
    ...options,
    onSuccess: (data, variables, context, mutation) => {
      queryClient.setQueryData(workflowKeys.detail(variables.workflowId), data)
      queryClient.invalidateQueries({ queryKey: workflowKeys.list() })
      options?.onSuccess?.(data, variables, context, mutation)
    },
  })
}

export function useDeleteWorkflow() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: deleteWorkflow,
    meta: { success: 'Workflow deleted' },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: workflowKeys.list() })
    },
  })
}

export function usePublishWorkflow(
  options?: UseMutationOptions<WorkflowPublishResult, Error, string>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: publishWorkflow,
    ...options,
    onSuccess: (data, workflowId, context, mutation) => {
      queryClient.invalidateQueries({ queryKey: workflowKeys.detail(workflowId) })
      queryClient.invalidateQueries({ queryKey: workflowKeys.list() })
      options?.onSuccess?.(data, workflowId, context, mutation)
    },
  })
}

export function useWorkflowVersions(workflowId: string | undefined) {
  return useQuery({
    queryKey: workflowKeys.versions(workflowId ?? ''),
    queryFn: () => listWorkflowVersions(workflowId as string),
    enabled: Boolean(workflowId),
  })
}

export interface RestoreWorkflowVersionVariables {
  workflowId: string
  versionNumber: number
}

export function useRestoreWorkflowVersion(
  options?: UseMutationOptions<WorkflowDetail, Error, RestoreWorkflowVersionVariables>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ workflowId, versionNumber }: RestoreWorkflowVersionVariables) =>
      restoreWorkflowVersion(workflowId, versionNumber),
    ...options,
    onSuccess: (data, variables, context, mutation) => {
      queryClient.setQueryData(workflowKeys.detail(variables.workflowId), data)
      queryClient.invalidateQueries({ queryKey: workflowKeys.list() })
      queryClient.invalidateQueries({ queryKey: workflowKeys.versions(variables.workflowId) })
      options?.onSuccess?.(data, variables, context, mutation)
    },
  })
}

export interface ExecuteWorkflowVariables {
  workflowId: string
  inputData: Record<string, unknown>
}

export function useExecuteWorkflow(
  options?: UseMutationOptions<
    WorkflowExecutionSummary,
    Error,
    ExecuteWorkflowVariables
  >,
) {
  return useMutation({
    mutationFn: ({ workflowId, inputData }: ExecuteWorkflowVariables) =>
      executeWorkflow(workflowId, inputData),
    ...options,
  })
}

export function useExecution(executionId: string | undefined) {
  return useQuery({
    queryKey: executionKeys.detail(executionId ?? ''),
    queryFn: () => getExecution(executionId as string),
    enabled: Boolean(executionId),
    refetchInterval: (query) => {
      const current = query.state.data
      if (!current) return false
      if (current.status === 'waiting_approval') return 3000
      return current.status === 'queued' || current.status === 'running' || current.status === 'retrying'
        ? 1500
        : false
    },
  })
}

export function useExecutionOverview(params?: ExecutionOverviewParams) {
  return useQuery({
    queryKey: executionKeys.overview(params?.from, params?.to),
    queryFn: () => getExecutionOverview(params),
    refetchInterval: 5000,
  })
}

export function useExecutionHistory(params: ExecutionHistoryParams) {
  return useQuery({
    queryKey: executionKeys.history(params),
    queryFn: () => getExecutionHistory(params),
    refetchInterval: 5000,
  })
}

export function useExecutionEvents(
  executionId: string | undefined,
  afterEventId?: number,
) {
  return useQuery({
    queryKey: executionKeys.events(executionId ?? '', afterEventId),
    queryFn: () => getExecutionEvents(executionId as string, afterEventId),
    enabled: Boolean(executionId),
  })
}

export function useCancelExecution(
  options?: UseMutationOptions<WorkflowExecutionSummary, Error, string>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: cancelExecution,
    ...options,
    onSuccess: (data, executionId, context, mutation) => {
      queryClient.invalidateQueries({ queryKey: executionKeys.detail(executionId) })
      options?.onSuccess?.(data, executionId, context, mutation)
    },
  })
}

export function useRetryExecution(
  options?: UseMutationOptions<WorkflowExecutionSummary, Error, string>,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: retryExecution,
    ...options,
    onSuccess: (data, executionId, context, mutation) => {
      queryClient.invalidateQueries({ queryKey: executionKeys.detail(executionId) })
      queryClient.invalidateQueries({ queryKey: executionKeys.detail(data.id) })
      options?.onSuccess?.(data, executionId, context, mutation)
    },
  })
}

// ------------------------------------------------------------ list management (Milestone 15)

function useListMutation<TVars, TData>(
  fn: (v: TVars) => Promise<TData>,
  success: string,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: fn,
    meta: { success },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: workflowKeys.list() })
    },
  })
}

export const useRenameWorkflow = () =>
  useListMutation(
    async (v: { id: string; name: string; description: string }) =>
      (await apiClient.put<WorkflowDetail>(`/workflows/${v.id}`, { name: v.name, description: v.description })).data,
    'Workflow updated',
  )

export const useArchiveWorkflow = () =>
  useListMutation(async (id: string) => (await apiClient.post<WorkflowDetail>(`/workflows/${id}/archive`)).data, 'Workflow archived')

export const useUnarchiveWorkflow = () =>
  useListMutation(async (id: string) => (await apiClient.post<WorkflowDetail>(`/workflows/${id}/unarchive`)).data, 'Workflow restored')

/** Copies the current *draft* definition into a new draft workflow named "Copy of …". */
export async function duplicateWorkflow(id: string): Promise<WorkflowDetail> {
  const source = await getWorkflow(id)
  const created = await createWorkflow({ name: `Copy of ${source.name}`.slice(0, 255), description: source.description ?? '' })
  const { data } = await apiClient.put<WorkflowDetail>(`/workflows/${created.id}/definition`, {
    definition: source.draft.definition,
  })
  return data
}

export const useDuplicateWorkflow = () => useListMutation(duplicateWorkflow, 'Workflow duplicated')
