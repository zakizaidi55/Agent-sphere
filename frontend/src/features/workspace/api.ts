import { apiClient, setActiveTenantId } from '@/lib/api-client'
import type {
  AuditEntry,
  InvitationRead,
  MemberRead,
  OrganizationRead,
  PlansResponse,
  SeriesPoint,
  SubscriptionRead,
  UsageEventRead,
  UsageSummary,
  WorkspaceRead,
} from '@/types/workspace'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

export const wsKeys = {
  all: ['workspace'] as const,
  ws: ['workspace', 'current'] as const,
  orgs: ['workspace', 'orgs'] as const,
  members: (id: string) => ['workspace', 'members', id] as const,
  invitations: ['workspace', 'invitations'] as const,
  audit: (p: unknown) => ['workspace', 'audit', p] as const,
  usage: ['usage'] as const,
}

export function apiErrorMessage(error: unknown): string {
  const e = error as { detail?: unknown; message?: string }
  if (e?.detail && typeof e.detail === 'object') {
    const d = e.detail as { message?: string; details?: unknown }
    if (d.message) return d.message
  }
  return e?.message ?? 'Request failed'
}

export const useWorkspace = () =>
  useQuery({ queryKey: wsKeys.ws, queryFn: async () => (await apiClient.get<WorkspaceRead>('/workspace')).data })

export const useOrganizations = () =>
  useQuery({ queryKey: wsKeys.orgs, queryFn: async () => (await apiClient.get<OrganizationRead[]>('/organizations')).data })

export const useMembers = (orgId: string | undefined) =>
  useQuery({
    queryKey: wsKeys.members(orgId ?? ''),
    enabled: !!orgId,
    queryFn: async () => (await apiClient.get<MemberRead[]>(`/organizations/${orgId}/members`)).data,
  })

export const useInvitations = (enabled: boolean) =>
  useQuery({
    queryKey: wsKeys.invitations,
    enabled,
    queryFn: async () =>
      (await apiClient.get<{ items: InvitationRead[] }>('/workspace/invitations', { params: { include_closed: true } })).data.items,
  })

export const useAuditLogs = (params: { action?: string; limit?: number; offset?: number }, enabled: boolean) =>
  useQuery({
    queryKey: wsKeys.audit(params),
    enabled,
    queryFn: async () =>
      (await apiClient.get<{ items: AuditEntry[]; total: number }>('/workspace/audit-logs', { params })).data,
  })

function useWsMutation<TVars, TData>(fn: (v: TVars) => Promise<TData>, keys: readonly unknown[][] = [wsKeys.all as unknown as unknown[]]) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: fn,
    onSuccess: () => Promise.all(keys.map((k) => qc.invalidateQueries({ queryKey: k }))),
  })
}

export const useUpdateWorkspace = () =>
  useWsMutation(async (v: { name?: string; description?: string }) => (await apiClient.patch<WorkspaceRead>('/workspace', v)).data)

export const useInvite = (orgId: string) =>
  useWsMutation(async (v: { email: string; roleName: string }) =>
    (await apiClient.post(`/organizations/${orgId}/members/invitations`, { email: v.email, role_name: v.roleName })).data as { token: string },
  )

export const useChangeRole = (orgId: string) =>
  useWsMutation(async (v: { membershipId: string; roleName: string }) =>
    (await apiClient.patch(`/organizations/${orgId}/members/${v.membershipId}/role`, { role_name: v.roleName })).data,
  )

export const useChangeMemberStatus = (orgId: string) =>
  useWsMutation(async (v: { membershipId: string; status: 'active' | 'suspended' }) =>
    (await apiClient.patch(`/organizations/${orgId}/members/${v.membershipId}/status`, { status: v.status })).data,
  )

export const useRemoveMember = (orgId: string) =>
  useWsMutation(async (membershipId: string) => {
    await apiClient.delete(`/organizations/${orgId}/members/${membershipId}`)
  })

export const useRevokeInvitation = () =>
  useWsMutation(async (id: string) => {
    await apiClient.delete(`/workspace/invitations/${id}`)
  })

export const useExtendInvitation = () =>
  useWsMutation(async (v: { id: string; days: number }) =>
    (await apiClient.post(`/workspace/invitations/${v.id}/extend`, { days: v.days })).data,
  )

export const useTransferOwnership = () =>
  useWsMutation(async (membershipId: string) =>
    (await apiClient.post('/workspace/transfer-ownership', { membershipId })).data,
  )

export const useDeactivate = () =>
  useWsMutation(async (confirmName: string) => (await apiClient.post('/workspace/deactivate', { confirmName })).data)
export const useReactivate = () => useWsMutation(async () => (await apiClient.post('/workspace/reactivate')).data)
export const useDeleteWorkspace = () =>
  useWsMutation(async (confirmName: string) => (await apiClient.delete('/workspace', { data: { confirmName } })).data)

/** Switch the active workspace: verify membership server-side, remember it, reload all data. */
export async function switchWorkspace(orgId: string): Promise<void> {
  await apiClient.post(`/organizations/${orgId}/switch`)
  setActiveTenantId(orgId)
  window.location.assign('/workspace')
}

// ----------------------------------------------------------------- usage & plans

export const useUsageSummary = () =>
  useQuery({
    queryKey: [...wsKeys.usage, 'summary'],
    refetchInterval: 30000,
    queryFn: async () => (await apiClient.get<UsageSummary>('/usage/summary')).data,
  })

export const useUsageSeries = (period: 'day' | 'month', days: number, resources: string[]) =>
  useQuery({
    queryKey: [...wsKeys.usage, 'series', period, days, resources],
    queryFn: async () =>
      (
        await apiClient.get<{ points: SeriesPoint[]; start: string; end: string }>('/usage/series', {
          params: { period, days, resource: resources },
          paramsSerializer: { indexes: null },
        })
      ).data,
  })

export const useUsageEvents = (resourceType: string | undefined, offset: number) =>
  useQuery({
    queryKey: [...wsKeys.usage, 'events', resourceType, offset],
    queryFn: async () =>
      (
        await apiClient.get<{ items: UsageEventRead[]; total: number }>('/usage/events', {
          params: { resourceType: resourceType || undefined, limit: 15, offset },
        })
      ).data,
  })

export const usePlans = () =>
  useQuery({ queryKey: ['plans'], queryFn: async () => (await apiClient.get<PlansResponse>('/plans')).data })

export const useSubscription = () =>
  useQuery({ queryKey: ['subscription'], queryFn: async () => (await apiClient.get<SubscriptionRead>('/subscription')).data })

export function useChangePlan() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (v: { planKey: string; reason?: string }) =>
      (await apiClient.put<{ from: string; to: string; direction: string; warnings: { resource: string; usedThisMonth: number; newLimit: number }[] }>(
        '/subscription', v)).data,
    onSuccess: () => Promise.all([
      qc.invalidateQueries({ queryKey: ['plans'] }),
      qc.invalidateQueries({ queryKey: ['subscription'] }),
      qc.invalidateQueries({ queryKey: wsKeys.usage }),
      qc.invalidateQueries({ queryKey: wsKeys.ws }),
    ]),
  })
}
