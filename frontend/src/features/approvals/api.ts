import { apiClient } from '@/lib/api-client'
import type {
  ApprovalActionResult,
  ApprovalDetail,
  ApprovalEventRead,
  ApprovalList,
  ApprovalScope,
  NotificationList,
} from '@/types/approval'
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationOptions,
} from '@tanstack/react-query'

export interface ApprovalListParams {
  scope: ApprovalScope
  status?: string
  workflowId?: string
  createdFrom?: string
  createdTo?: string
  limit?: number
  offset?: number
}

export const approvalKeys = {
  all: ['approvals'] as const,
  list: (p: ApprovalListParams) => [...approvalKeys.all, 'list', p] as const,
  detail: (id: string) => [...approvalKeys.all, 'detail', id] as const,
  notifications: () => ['notifications'] as const,
}

export function useApprovals(params: ApprovalListParams) {
  return useQuery({
    queryKey: approvalKeys.list(params),
    queryFn: async () =>
      (
        await apiClient.get<ApprovalList>('/approvals', {
          params: {
            scope: params.scope,
            status: params.status || undefined,
            workflow_id: params.workflowId || undefined,
            created_from: params.createdFrom || undefined,
            created_to: params.createdTo || undefined,
            limit: params.limit ?? 25,
            offset: params.offset ?? 0,
          },
        })
      ).data,
    refetchInterval: 15_000,
  })
}

export function useApproval(id: string | undefined) {
  return useQuery({
    queryKey: approvalKeys.detail(id ?? ''),
    enabled: !!id,
    queryFn: async () => (await apiClient.get<ApprovalDetail>(`/approvals/${id}`)).data,
    refetchInterval: 15_000,
  })
}

function useApprovalMutation<TVars>(
  fn: (vars: TVars) => Promise<unknown>,
  options?: Omit<UseMutationOptions<unknown, Error, TVars>, 'mutationFn'>,
) {
  const queryClient = useQueryClient()
  return useMutation<unknown, Error, TVars>({
    ...options,
    mutationFn: fn,
    onSuccess: (...args) => {
      void queryClient.invalidateQueries({ queryKey: approvalKeys.all })
      void queryClient.invalidateQueries({ queryKey: approvalKeys.notifications() })
      void queryClient.invalidateQueries({ queryKey: ['executions'] })
      return options?.onSuccess?.(...args)
    },
  })
}

type DecisionVars = { id: string; comment?: string }

export const useDecideApproval = (
  action: 'approve' | 'reject' | 'cancel',
  options?: Omit<UseMutationOptions<unknown, Error, DecisionVars>, 'mutationFn'>,
) =>
  useApprovalMutation(
    async ({ id, comment }: DecisionVars) =>
      (
        await apiClient.post<ApprovalActionResult>(`/approvals/${id}/${action}`, {
          comment: comment || undefined,
        })
      ).data,
    options,
  )

export const useAddApprovalComment = (
  options?: Omit<UseMutationOptions<unknown, Error, { id: string; comment: string }>, 'mutationFn'>,
) =>
  useApprovalMutation(
    async ({ id, comment }: { id: string; comment: string }) =>
      (await apiClient.post<ApprovalEventRead>(`/approvals/${id}/comments`, { comment })).data,
    options,
  )

export function useNotifications() {
  return useQuery({
    queryKey: approvalKeys.notifications(),
    queryFn: async () => (await apiClient.get<NotificationList>('/notifications')).data,
    refetchInterval: 15_000,
    retry: false,
  })
}

export const useMarkNotificationsRead = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (id?: string) => {
      await apiClient.post(id ? `/notifications/${id}/read` : '/notifications/read-all')
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: approvalKeys.notifications() }),
  })
}

/** Backend error text (`detail`) from an axios error. */
export function approvalErrorMessage(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string') return detail
  return (error as Error)?.message ?? 'Request failed'
}
