import { apiClient } from '@/lib/api-client'
import type {
  EventTypeRead,
  SchedulePreview,
  TriggerAction,
  TriggerCreatePayload,
  TriggerRead,
  TriggerRunRead,
  TriggerType,
  TriggerWithSecret,
  WebhookDeliveryRead,
} from '@/types/trigger'
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationOptions,
} from '@tanstack/react-query'

export const triggerKeys = {
  all: ['triggers'] as const,
  list: (workflowId?: string, type?: TriggerType) =>
    [...triggerKeys.all, 'list', workflowId ?? '', type ?? ''] as const,
  detail: (id: string) => [...triggerKeys.all, 'detail', id] as const,
  runs: (id: string) => [...triggerKeys.all, 'runs', id] as const,
  deliveries: (id: string) => [...triggerKeys.all, 'deliveries', id] as const,
  eventTypes: () => [...triggerKeys.all, 'event-types'] as const,
}

/** Extracts the backend's `detail` message from an axios error. */
export function apiErrorMessage(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })
    ?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') {
    const message = (detail as { message?: unknown }).message
    if (typeof message === 'string') return message
    return JSON.stringify(detail)
  }
  return (error as Error)?.message ?? 'Request failed'
}

export function useTriggers(params: { workflowId?: string; type?: TriggerType } = {}) {
  return useQuery({
    queryKey: triggerKeys.list(params.workflowId, params.type),
    queryFn: async () => {
      const { data } = await apiClient.get<TriggerRead[]>('/triggers', {
        params: { workflow_id: params.workflowId, type: params.type },
      })
      return data
    },
    refetchInterval: 15_000,
  })
}

export function useTrigger(id: string | undefined) {
  return useQuery({
    queryKey: triggerKeys.detail(id ?? ''),
    enabled: !!id,
    queryFn: async () => (await apiClient.get<TriggerRead>(`/triggers/${id}`)).data,
    refetchInterval: 15_000,
  })
}

export function useTriggerRuns(id: string | undefined) {
  return useQuery({
    queryKey: triggerKeys.runs(id ?? ''),
    enabled: !!id,
    queryFn: async () =>
      (await apiClient.get<TriggerRunRead[]>(`/triggers/${id}/runs`)).data,
    refetchInterval: 10_000,
  })
}

export function useWebhookDeliveries(id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: triggerKeys.deliveries(id ?? ''),
    enabled: !!id && enabled,
    queryFn: async () =>
      (await apiClient.get<WebhookDeliveryRead[]>(`/triggers/${id}/deliveries`)).data,
    refetchInterval: 10_000,
  })
}

export function useEventTypes() {
  return useQuery({
    queryKey: triggerKeys.eventTypes(),
    queryFn: async () =>
      (await apiClient.get<EventTypeRead[]>('/triggers/event-types')).data,
    staleTime: 5 * 60_000,
  })
}

export async function previewSchedule(
  config: Record<string, unknown>,
  count = 5,
): Promise<SchedulePreview> {
  const { data } = await apiClient.post<SchedulePreview>('/triggers/schedule-preview', {
    config,
    count,
  })
  return data
}

function useInvalidating<TData, TVars>(
  fn: (vars: TVars) => Promise<TData>,
  options?: Omit<UseMutationOptions<TData, Error, TVars>, 'mutationFn'>,
) {
  const queryClient = useQueryClient()
  return useMutation<TData, Error, TVars>({
    ...options,
    mutationFn: fn,
    onSuccess: (...args) => {
      void queryClient.invalidateQueries({ queryKey: triggerKeys.all })
      return options?.onSuccess?.(...args)
    },
  })
}

export const useCreateTrigger = (
  options?: Omit<UseMutationOptions<TriggerWithSecret, Error, TriggerCreatePayload>, 'mutationFn'>,
) =>
  useInvalidating(
    async (payload: TriggerCreatePayload) =>
      (await apiClient.post<TriggerWithSecret>('/triggers', payload)).data,
    options,
  )

export const useUpdateTrigger = (
  options?: Omit<
    UseMutationOptions<TriggerRead, Error, { id: string; name?: string; config?: Record<string, unknown> }>,
    'mutationFn'
  >,
) =>
  useInvalidating(
    async ({ id, ...body }: { id: string; name?: string; config?: Record<string, unknown> }) =>
      (await apiClient.patch<TriggerRead>(`/triggers/${id}`, body)).data,
    options,
  )

export const useTriggerAction = (
  options?: Omit<UseMutationOptions<TriggerRead, Error, { id: string; action: TriggerAction }>, 'mutationFn'>,
) =>
  useInvalidating(
    async ({ id, action }: { id: string; action: TriggerAction }) =>
      (await apiClient.post<TriggerRead>(`/triggers/${id}/${action}`)).data,
    options,
  )

export const useRotateSecret = (
  options?: Omit<
    UseMutationOptions<TriggerWithSecret, Error, { id: string; graceSeconds?: number }>,
    'mutationFn'
  >,
) =>
  useInvalidating(
    async ({ id, graceSeconds }: { id: string; graceSeconds?: number }) =>
      (
        await apiClient.post<TriggerWithSecret>(`/triggers/${id}/rotate-secret`, {
          graceSeconds,
        })
      ).data,
    options,
  )

export const useDeleteTrigger = (
  options?: Omit<UseMutationOptions<void, Error, string>, 'mutationFn'>,
) =>
  useInvalidating(async (id: string) => {
    await apiClient.delete(`/triggers/${id}`)
  }, options)
