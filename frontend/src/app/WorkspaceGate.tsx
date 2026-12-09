import { Skeleton } from '@/components/ui/skeleton'
import { useOrganizations } from '@/features/workspace/api'
import { getActiveTenantId, setActiveTenantId } from '@/lib/api-client'
import { Navigate, Outlet } from 'react-router-dom'

/** Makes sure there is a valid active workspace before any workspace-scoped page mounts:
 *  none -> onboarding; stale/unknown stored id -> the first workspace the user belongs to. */
export function WorkspaceGate() {
  const { data: orgs, isLoading, error, refetch } = useOrganizations()
  if (isLoading) {
    return (
      <div className="space-y-3 p-8" aria-busy="true" aria-label="Loading workspace">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-40 w-full" />
      </div>
    )
  }
  if (error || !orgs) {
    return (
      <div className="p-8">
        <p role="alert" className="text-sm text-destructive">Could not load your workspaces: {(error as Error | null)?.message}</p>
        <button className="mt-2 text-sm underline" onClick={() => refetch()}>Retry</button>
      </div>
    )
  }
  if (orgs.length === 0) return <Navigate to="/onboarding" replace />
  const stored = getActiveTenantId()
  if (!stored || !orgs.some((o) => o.id === stored)) setActiveTenantId(orgs[0].id)
  return <Outlet />
}
