import { useWorkspace } from '@/features/workspace/api'

/** Display-only permission helper. While the workspace is loading nothing is granted. */
export function usePermissions() {
  const { data, isLoading, error } = useWorkspace()
  const perms = new Set(data?.permissions ?? [])
  return { can: (p: string) => perms.has(p), isLoading, error, workspace: data }
}
