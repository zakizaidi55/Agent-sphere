import { hasSession, subscribeSession } from '@/lib/api-client'
import { useSyncExternalStore } from 'react'

/** Reactive "is there a session token" (the backend still validates it on every call). */
export function useHasSession(): boolean {
  return useSyncExternalStore(subscribeSession, hasSession, () => false)
}
