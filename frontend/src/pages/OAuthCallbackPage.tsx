import { Button } from '@/components/ui/button'
import { apiErrorMessage, completeOAuth, toolKeys } from '@/features/tools/api'
import { useQueryClient } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

/** Landing page the OAuth provider redirects to. It forwards the one-time
 * code + signed state to the authenticated API (never handled unauthenticated). */
export function OAuthCallbackPage() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const started = useRef(false)

  useEffect(() => {
    if (started.current) return
    started.current = true
    const providerError = params.get('error')
    const code = params.get('code')
    const state = params.get('state')
    if (providerError) {
      setError(`The provider reported an error: ${providerError}`)
      return
    }
    if (!code || !state) {
      setError('Missing authorization code or state.')
      return
    }
    completeOAuth({ code, state })
      .then(async () => {
        await qc.invalidateQueries({ queryKey: toolKeys.connections })
        navigate('/tools', { replace: true })
      })
      .catch((e) => setError(apiErrorMessage(e)))
  }, [params, navigate, qc])

  return (
    <div className="mx-auto max-w-md p-8 text-center">
      {error ? (
        <>
          <p role="alert" className="mb-4 text-sm text-destructive">
            {error}
          </p>
          <Button onClick={() => navigate('/tools')}>Back to integrations</Button>
        </>
      ) : (
        <div className="flex items-center justify-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Finishing connection…
        </div>
      )}
    </div>
  )
}
