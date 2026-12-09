import { toast } from '@/lib/toast'
import { MutationCache, QueryClient } from '@tanstack/react-query'

declare module '@tanstack/react-query' {
  interface Register {
    mutationMeta: { success?: string; silent?: boolean }
  }
}

/** One place for the data-fetching policy:
 *  - failed mutations show a toast (quota rejections get the global banner instead; `meta.silent` opts out)
 *  - mutations may declare `meta.success` for a success toast
 *  - no automatic retries on 4xx, one on network/5xx; no refetch on window focus */
export function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: (count, error) => {
          const status = (error as { status?: number }).status
          return count < 1 && (!status || status >= 500)
        },
        refetchOnWindowFocus: false,
        staleTime: 5_000,
      },
    },
    mutationCache: new MutationCache({
      onError: (error, _v, _c, mutation) => {
        if (mutation.meta?.silent) return
        if ((error as { quota?: unknown }).quota) return
        toast.error(error instanceof Error ? error.message : 'Something went wrong')
      },
      onSuccess: (_d, _v, _c, mutation) => {
        if (mutation.meta?.success) toast.success(mutation.meta.success)
      },
    }),
  })
}
