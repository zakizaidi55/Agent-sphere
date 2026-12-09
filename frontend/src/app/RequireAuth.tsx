import { useHasSession } from '@/app/session'
import { Navigate, Outlet, useLocation } from 'react-router-dom'

/** Route protection: no session -> /login (remembering where the user was going). */
export function RequireAuth() {
  const has = useHasSession()
  const location = useLocation()
  if (!has) {
    const next = location.pathname + location.search
    return <Navigate to={`/login${next && next !== '/' ? `?next=${encodeURIComponent(next)}` : ''}`} replace />
  }
  return <Outlet />
}
