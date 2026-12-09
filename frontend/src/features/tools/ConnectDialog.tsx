import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import {
  apiErrorMessage,
  startOAuth,
  useCreateConnection,
} from '@/features/tools/api'
import {
  buildCredentials,
  fieldLabel,
  isSecretField,
  parseList,
} from '@/features/tools/helpers'
import type { ProviderRead } from '@/types/tools'
import { Loader2 } from 'lucide-react'
import { useState } from 'react'

const CONFIG_LABELS: Record<string, string> = {
  allowedHosts: 'Allowed hosts (comma separated)',
  fromAddress: 'From address',
}

export function ConnectDialog({
  open,
  onOpenChange,
  providers,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  providers: ProviderRead[]
}) {
  const [providerKey, setProviderKey] = useState('')
  const [authTypeKey, setAuthTypeKey] = useState('')
  const [name, setName] = useState('')
  const [scope, setScope] = useState<'tenant' | 'user'>('tenant')
  const [values, setValues] = useState<Record<string, string>>({})
  const [config, setConfig] = useState<Record<string, string>>({})
  const [oauthAccess, setOauthAccess] = useState<'read' | 'write'>('read')
  const [error, setError] = useState<string | null>(null)
  const [redirecting, setRedirecting] = useState(false)
  const create = useCreateConnection()

  const provider = providers.find((p) => p.provider === providerKey)
  const authType =
    provider?.authTypes.find((a) => a.authType === authTypeKey) ??
    provider?.authTypes[0]

  const reset = () => {
    setProviderKey('')
    setAuthTypeKey('')
    setName('')
    setValues({})
    setConfig({})
    setError(null)
  }

  const submit = async () => {
    if (!provider || !authType) return
    setError(null)
    const cfg: Record<string, unknown> = {}
    for (const field of provider.configFields) {
      const raw = (config[field] ?? '').trim()
      if (!raw) continue
      cfg[field] = field === 'allowedHosts' ? parseList(raw) : raw
    }
    try {
      await create.mutateAsync({
        provider: provider.provider,
        name: name.trim(),
        authType: authType.authType,
        credentials: buildCredentials(values),
        config: cfg,
        scope,
      })
      reset()
      onOpenChange(false)
    } catch (e) {
      setError(apiErrorMessage(e))
    }
  }

  const connectWithOAuth = async () => {
    if (!provider) return
    setError(null)
    setRedirecting(true)
    try {
      const { url } = await startOAuth({
        provider: provider.provider,
        name: name.trim(),
        access: oauthAccess,
        scope,
      })
      window.location.assign(url)
    } catch (e) {
      setRedirecting(false)
      setError(apiErrorMessage(e))
    }
  }

  const oauthAvailable = provider?.oauth.supported ?? false

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogHeader>
        <DialogTitle>Connect an integration</DialogTitle>
        <DialogDescription>
          Credentials are encrypted at rest and never shown again after saving.
        </DialogDescription>
      </DialogHeader>
      <div className="space-y-3">
        <div className="space-y-1.5">
          <Label htmlFor="conn-provider">Provider</Label>
          <Select
            id="conn-provider"
            value={providerKey}
            onChange={(e) => {
              setProviderKey(e.target.value)
              setAuthTypeKey('')
              setValues({})
              setConfig({})
            }}
          >
            <option value="">Select a provider…</option>
            {providers.map((p) => (
              <option key={p.provider} value={p.provider}>
                {p.label}
              </option>
            ))}
          </Select>
        </div>

        {provider && authType && (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="conn-name">Connection name</Label>
              <Input
                id="conn-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Engineering GitHub"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="conn-scope">Who can use it</Label>
              <Select
                id="conn-scope"
                value={scope}
                onChange={(e) => setScope(e.target.value as 'tenant' | 'user')}
              >
                <option value="tenant">Everyone in this organization</option>
                <option value="user">Only me</option>
              </Select>
            </div>
            {provider.authTypes.length > 1 && (
              <div className="space-y-1.5">
                <Label htmlFor="conn-auth">Authentication</Label>
                <Select
                  id="conn-auth"
                  value={authType.authType}
                  onChange={(e) => {
                    setAuthTypeKey(e.target.value)
                    setValues({})
                  }}
                >
                  {provider.authTypes.map((a) => (
                    <option key={a.authType} value={a.authType}>
                      {a.authType === 'oauth' ? 'OAuth' : a.authType.replace(/_/g, ' ')}
                    </option>
                  ))}
                </Select>
              </div>
            )}

            {authType.authType === 'oauth' ? (
              <div className="space-y-2 rounded-md border p-3 text-sm">
                {oauthAvailable && provider.oauth.configured ? (
                  <>
                    <div className="space-y-1.5">
                      <Label htmlFor="conn-access">Requested access</Label>
                      <Select
                        id="conn-access"
                        value={oauthAccess}
                        onChange={(e) => setOauthAccess(e.target.value as 'read' | 'write')}
                      >
                        <option value="read">Read only</option>
                        <option value="write">Read and write</option>
                      </Select>
                    </div>
                    <Button
                      onClick={connectWithOAuth}
                      disabled={!name.trim() || redirecting}
                    >
                      {redirecting && <Loader2 className="h-4 w-4 animate-spin" />}
                      Continue to {provider.label}
                    </Button>
                  </>
                ) : (
                  <p className="text-muted-foreground" data-testid="oauth-not-configured">
                    OAuth for {provider.label} is not configured on this server. An
                    administrator must set the provider's OAuth client ID and secret
                    (see the integration setup docs), or you can connect with an API
                    key / token instead.
                  </p>
                )}
              </div>
            ) : (
              <>
                {authType.fields.map((field) => (
                  <div key={field} className="space-y-1.5">
                    <Label htmlFor={`cred-${field}`}>{fieldLabel(field)}</Label>
                    <Input
                      id={`cred-${field}`}
                      type={isSecretField(authType, field) ? 'password' : 'text'}
                      autoComplete="off"
                      value={values[field] ?? ''}
                      onChange={(e) => setValues({ ...values, [field]: e.target.value })}
                    />
                  </div>
                ))}
                {provider.provider === 'smtp' && (
                  <>
                    {['port', 'username', 'password', 'security'].map((field) => (
                      <div key={field} className="space-y-1.5">
                        <Label htmlFor={`cred-${field}`}>
                          {fieldLabel(field)}
                          {field === 'security' ? ' (starttls, ssl or none)' : ' (optional)'}
                        </Label>
                        <Input
                          id={`cred-${field}`}
                          type={field === 'password' ? 'password' : 'text'}
                          autoComplete="off"
                          value={values[field] ?? ''}
                          onChange={(e) =>
                            setValues({ ...values, [field]: e.target.value })
                          }
                        />
                      </div>
                    ))}
                  </>
                )}
                {provider.configFields.map((field) => (
                  <div key={field} className="space-y-1.5">
                    <Label htmlFor={`cfg-${field}`}>{CONFIG_LABELS[field] ?? field}</Label>
                    <Input
                      id={`cfg-${field}`}
                      value={config[field] ?? ''}
                      onChange={(e) => setConfig({ ...config, [field]: e.target.value })}
                    />
                  </div>
                ))}
              </>
            )}
          </>
        )}
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={() => onOpenChange(false)}>
          Cancel
        </Button>
        {authType && authType.authType !== 'oauth' && (
          <Button onClick={submit} disabled={!name.trim() || create.isPending}>
            {create.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            Connect
          </Button>
        )}
      </DialogFooter>
    </Dialog>
  )
}
