import { parseQuotaIssue, publishQuotaIssue } from '@/lib/quota-events'
import axios from 'axios'

/**
 * Shared Axios instance for the AgentSphere backend.
 *
 * - Tenant scoping is enforced server-side from the verified membership; the active workspace id is
 *   only sent as an `X-Tenant-Id` *hint* that the backend re-verifies on every request.
 * - Sessions: a real login stores an access + refresh token; a 401 triggers one single-flight refresh,
 *   and if that fails the session is cleared and listeners (the router) send the user to /login.
 * - Local development keeps the dev-token session (disabled once a user logs in/out explicitly).
 * - Structured quota/plan rejections (402/423) are published for the global banner.
 */
const ACCESS_KEY = 'agentsphere_dev_token_v2' // historical name; holds the access token for any session type
const REFRESH_KEY = 'agentsphere_refresh_token'
const TENANT_KEY = 'agentsphere_tenant_id'
const NO_DEV_KEY = 'agentsphere_no_dev_session'

export const apiClient = axios.create({
  baseURL: '/api/v1',
  headers: { 'Content-Type': 'application/json' },
})

const store = {
  get: (k: string): string | null => {
    try {
      return localStorage.getItem(k)
    } catch {
      return null
    }
  },
  set: (k: string, v: string) => {
    try {
      localStorage.setItem(k, v)
    } catch {
      /* storage unavailable: session lives only for this page */
    }
  },
  del: (k: string) => {
    try {
      localStorage.removeItem(k)
    } catch {
      /* ignore */
    }
  },
}

// ------------------------------------------------------------------ session

type Listener = () => void
const sessionListeners = new Set<Listener>()
const notifySession = () => sessionListeners.forEach((l) => l())
export const subscribeSession = (cb: Listener) => {
  sessionListeners.add(cb)
  return () => sessionListeners.delete(cb)
}

export const getDevAccessToken = (): string | null => store.get(ACCESS_KEY)
export const getAccessToken = getDevAccessToken
export const getRefreshToken = (): string | null => store.get(REFRESH_KEY)
export const hasSession = (): boolean => !!getAccessToken()
export const isDevSessionAllowed = (): boolean => !store.get(NO_DEV_KEY)

/** Called after a real login: disables the silent dev session so an expired login is never replaced by it. */
export function setSession(access: string, refresh?: string | null) {
  store.set(ACCESS_KEY, access)
  if (refresh) store.set(REFRESH_KEY, refresh)
  notifySession()
}

export function clearSession({ disableDev = true }: { disableDev?: boolean } = {}) {
  store.del(ACCESS_KEY)
  store.del(REFRESH_KEY)
  store.del(TENANT_KEY)
  if (disableDev) store.set(NO_DEV_KEY, '1')
  notifySession()
}

export function markRealLogin() {
  store.set(NO_DEV_KEY, '1')
}

export function getActiveTenantId(): string | null {
  return store.get(TENANT_KEY)
}
export function setActiveTenantId(id: string | null) {
  if (id) store.set(TENANT_KEY, id)
  else store.del(TENANT_KEY)
}

export async function ensureDevSession(force = false): Promise<void> {
  if (!isDevSessionAllowed()) return
  if (!force && getAccessToken()) return
  try {
    const { data } = await axios.post('/api/v1/auth/dev-token', {})
    store.set(ACCESS_KEY, data.access_token)
    notifySession()
  } catch {
    /* dev tokens are disabled outside development: the login page takes over */
  }
}

export async function loginWithPassword(email: string, password: string) {
  const { data } = await axios.post('/api/v1/auth/login', { email, password })
  markRealLogin()
  setSession(data.access_token, data.refresh_token)
}

export async function registerAccount(email: string, password: string, firstName?: string, lastName?: string) {
  await axios.post('/api/v1/auth/register', { email, password, first_name: firstName, last_name: lastName })
}

export async function logout() {
  const refresh = getRefreshToken()
  try {
    if (refresh) await axios.post('/api/v1/auth/logout', { refresh_token: refresh })
  } catch {
    /* the local session is cleared regardless */
  }
  clearSession()
}

// -------------------------------------------------------------- interceptors

apiClient.interceptors.request.use((config) => {
  const token = getAccessToken()
  if (token) config.headers.Authorization = `Bearer ${token}`
  const tenant = getActiveTenantId()
  if (tenant) config.headers['X-Tenant-Id'] = tenant
  return config
})

let refreshing: Promise<boolean> | null = null

async function refreshSession(): Promise<boolean> {
  const refresh = getRefreshToken()
  if (!refresh) return false
  refreshing ??= axios
    .post('/api/v1/auth/refresh', { refresh_token: refresh })
    .then(({ data }) => {
      setSession(data.access_token, data.refresh_token)
      return true
    })
    .catch(() => false)
    .finally(() => {
      refreshing = null
    })
  return refreshing
}

interface RetryConfig {
  _retried?: boolean
  url?: string
}

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const original = error.config as (RetryConfig & Record<string, unknown>) | undefined
    const isAuthCall = typeof original?.url === 'string' && original.url.startsWith('/auth/')
    if (error.response?.status === 401 && original && !original._retried && !isAuthCall) {
      original._retried = true
      if (await refreshSession()) return apiClient(original)
      if (!getRefreshToken() && isDevSessionAllowed()) {
        store.del(ACCESS_KEY)
        await ensureDevSession(true)
        if (getAccessToken()) return apiClient(original)
      }
      clearSession({ disableDev: false }) // expired/invalid: back to the login screen
    }
    if (error.response) {
      const detail = error.response.data?.detail ?? error.response.statusText
      const message =
        typeof detail === 'string' ? detail : (detail?.message ?? JSON.stringify(detail))
      const quota = parseQuotaIssue(error.response.status, error.response.data?.detail)
      if (quota) publishQuotaIssue(quota)
      const err = new Error(message) as Error & { status?: number; quota?: unknown; detail?: unknown }
      err.status = error.response.status
      err.detail = error.response.data?.detail
      if (quota) err.quota = quota
      return Promise.reject(err)
    }
    return Promise.reject(error)
  },
)
