import axios from 'axios'

/**
 * Shared Axios instance for talking to the AgentSphere backend.
 *
 * Tenant scoping is enforced server-side from the authenticated session;
 * the client never sends a tenant id explicitly.
 */
export const apiClient = axios.create({
  baseURL: '/api/v1',
  headers: {
    'Content-Type': 'application/json',
  },
})

const DEV_TOKEN_STORAGE_KEY = 'agentsphere_dev_token_v2'

export function getDevAccessToken(): string | null {
  return localStorage.getItem(DEV_TOKEN_STORAGE_KEY)
}

apiClient.interceptors.request.use((config) => {
  const token = localStorage.getItem(DEV_TOKEN_STORAGE_KEY)
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})


export async function ensureDevSession(force = false): Promise<void> {
  if (!force && localStorage.getItem(DEV_TOKEN_STORAGE_KEY)) return
  try {
    const { data } = await axios.post('/api/v1/auth/dev-token', {})
    localStorage.setItem(DEV_TOKEN_STORAGE_KEY, data.access_token)
  } catch {
  }
}

let isRefreshingDevSession = false

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config
    if (
      error.response?.status === 401 &&
      originalRequest &&
      !originalRequest._retried &&
      !isRefreshingDevSession
    ) {
      originalRequest._retried = true
      isRefreshingDevSession = true
      try {
        localStorage.removeItem(DEV_TOKEN_STORAGE_KEY)
        await ensureDevSession(true)
        return apiClient(originalRequest)
      } finally {
        isRefreshingDevSession = false
      }
    }
    if (error.response) {
      const detail = error.response.data?.detail ?? error.response.statusText
      const message =
        typeof detail === 'string'
          ? detail
          : (detail?.message ?? JSON.stringify(detail))
      return Promise.reject(new Error(message))
    }
    return Promise.reject(error)
  },
)

