import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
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
import { ConnectDialog } from '@/features/tools/ConnectDialog'
import {
  apiErrorMessage,
  useConnections,
  useProviders,
  useRevokeConnection,
  useRotateConnection,
  useTestConnection,
  useToolCatalog,
  useToolExecutions,
} from '@/features/tools/api'
import { fieldLabel, statusTone } from '@/features/tools/helpers'
import type { ConnectionRead, ProviderRead, ToolRead } from '@/types/tools'
import { Loader2, Plug, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

type Tab = 'catalog' | 'connections' | 'history'
const TABS: { id: Tab; label: string }[] = [
  { id: 'catalog', label: 'Tool catalog' },
  { id: 'connections', label: 'Connections' },
  { id: 'history', label: 'Execution history' },
]

const fmt = (iso?: string | null) => (iso ? new Date(iso).toLocaleString() : '—')

function availabilityLabel(tool: ToolRead): string {
  const { status, reason } = tool.availability
  if (status === 'available') return 'Ready'
  if (status === 'requires_connection') return 'Needs a connection'
  return reason ?? 'Unavailable'
}

function ToolDetailDialog({ tool, onClose }: { tool: ToolRead | null; onClose: () => void }) {
  if (!tool) return null
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogHeader>
        <DialogTitle>{tool.name}</DialogTitle>
        <DialogDescription>
          <span className="font-mono">{tool.key}</span> · v{tool.version}
        </DialogDescription>
      </DialogHeader>
      <div className="max-h-[60vh] space-y-3 overflow-y-auto text-sm">
        <p>{tool.description}</p>
        <div className="flex flex-wrap gap-1.5">
          <Badge variant="outline">{tool.category}</Badge>
          <Badge variant={tool.risk === 'read' ? 'secondary' : 'warning'}>
            {tool.risk === 'read' ? 'read-only' : `${tool.risk} access`}
          </Badge>
          <Badge variant="outline">
            timeout {tool.timeoutSeconds}s · {tool.retry.maxAttempts} attempt(s)
          </Badge>
          {tool.provider && <Badge variant="outline">connection: {tool.provider}</Badge>}
        </div>
        {tool.docs && <p className="text-muted-foreground">{tool.docs}</p>}
        <div>
          <h3 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">
            Input schema
          </h3>
          <pre className="overflow-x-auto rounded bg-muted p-2 text-xs">
            {JSON.stringify(tool.inputSchema, null, 2)}
          </pre>
        </div>
        {tool.outputSchema && (
          <div>
            <h3 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">
              Output schema
            </h3>
            <pre className="overflow-x-auto rounded bg-muted p-2 text-xs">
              {JSON.stringify(tool.outputSchema, null, 2)}
            </pre>
          </div>
        )}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onClose}>
          Close
        </Button>
      </DialogFooter>
    </Dialog>
  )
}

function Catalog() {
  const { data, isLoading, error } = useToolCatalog()
  const [category, setCategory] = useState('')
  const [selected, setSelected] = useState<ToolRead | null>(null)
  if (isLoading) return <Loader2 className="h-5 w-5 animate-spin" />
  if (error) return <p role="alert" className="text-sm text-destructive">{apiErrorMessage(error)}</p>
  const tools = (data?.tools ?? []).filter((t) => !category || t.category === category)
  return (
    <div className="space-y-3">
      <div className="max-w-xs">
        <Select
          aria-label="Filter by category"
          value={category}
          onChange={(e) => setCategory(e.target.value)}
        >
          <option value="">All categories</option>
          {data?.categories.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </Select>
      </div>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {tools.map((tool) => (
          <Card key={tool.key}>
            <CardContent className="space-y-2 p-4">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="font-medium">{tool.name}</p>
                  <p className="font-mono text-xs text-muted-foreground">{tool.key}</p>
                </div>
                <Badge variant={tool.risk === 'read' ? 'secondary' : 'warning'}>
                  {tool.risk === 'read' ? 'read' : 'write'}
                </Badge>
              </div>
              <p className="text-sm text-muted-foreground">{tool.description}</p>
              <div className="flex items-center justify-between">
                <span className="text-xs text-muted-foreground">{availabilityLabel(tool)}</span>
                <Button size="sm" variant="outline" onClick={() => setSelected(tool)}>
                  Details
                </Button>
              </div>
            </CardContent>
          </Card>
        ))}
      </div>
      <ToolDetailDialog tool={selected} onClose={() => setSelected(null)} />
    </div>
  )
}

function RotateDialog({
  conn,
  provider,
  onClose,
}: {
  conn: ConnectionRead | null
  provider?: ProviderRead
  onClose: () => void
}) {
  const rotate = useRotateConnection()
  const [values, setValues] = useState<Record<string, string>>({})
  const [error, setError] = useState<string | null>(null)
  if (!conn) return null
  const authType = provider?.authTypes.find((a) => a.authType === conn.authType)
  const fields = authType?.fields ?? []
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogHeader>
        <DialogTitle>Rotate credentials</DialogTitle>
        <DialogDescription>
          Enter the new secret for “{conn.name}”. The old one is replaced immediately.
        </DialogDescription>
      </DialogHeader>
      <div className="space-y-3">
        {fields.map((f) => (
          <div key={f} className="space-y-1.5">
            <Label htmlFor={`rot-${f}`}>{fieldLabel(f)}</Label>
            <Input
              id={`rot-${f}`}
              type={authType?.secretFields.includes(f) ? 'password' : 'text'}
              autoComplete="off"
              value={values[f] ?? ''}
              onChange={(e) => setValues({ ...values, [f]: e.target.value })}
            />
          </div>
        ))}
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button
          disabled={rotate.isPending}
          onClick={async () => {
            try {
              const creds = Object.fromEntries(Object.entries(values).filter(([, v]) => v))
              await rotate.mutateAsync({ id: conn.id, credentials: creds })
              onClose()
            } catch (e) {
              setError(apiErrorMessage(e))
            }
          }}
        >
          Rotate
        </Button>
      </DialogFooter>
    </Dialog>
  )
}

function Connections() {
  const { data: conns, isLoading, error } = useConnections()
  const { data: providers } = useProviders()
  const revoke = useRevokeConnection()
  const test = useTestConnection()
  const [open, setOpen] = useState(false)
  const [rotating, setRotating] = useState<ConnectionRead | null>(null)
  const [disconnecting, setDisconnecting] = useState<ConnectionRead | null>(null)
  const [testResult, setTestResult] = useState<Record<string, { ok: boolean; message: string }>>({})

  if (isLoading) return <Loader2 className="h-5 w-5 animate-spin" />
  if (error) return <p role="alert" className="text-sm text-destructive">{apiErrorMessage(error)}</p>
  const visible = (conns ?? []).filter((c) => c.status !== 'revoked')

  return (
    <div className="space-y-3">
      <div className="flex justify-end">
        <Button onClick={() => setOpen(true)} disabled={!providers}>
          <Plus className="h-4 w-4" />
          Connect integration
        </Button>
      </div>
      {visible.length === 0 ? (
        <Card>
          <CardContent className="p-8 text-center text-sm text-muted-foreground">
            <Plug className="mx-auto mb-2 h-5 w-5" />
            No integrations connected yet. Connect one to let agents use tools like
            GitHub, Slack, email, Google Drive, web search or HTTP APIs.
          </CardContent>
        </Card>
      ) : (
        visible.map((c) => {
          const result = testResult[c.id]
          return (
            <Card key={c.id}>
              <CardContent className="space-y-2 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="font-medium">{c.name}</p>
                    <p className="text-xs text-muted-foreground">
                      {c.providerLabel} · {c.authType} ·{' '}
                      {c.scope === 'tenant' ? 'shared with organization' : 'personal'}
                      {c.secretHint && <> · secret {c.secretHint}</>}
                    </p>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Badge variant={statusTone(c.status)}>{c.status}</Badge>
                    {c.lastCheckOk != null && (
                      <Badge variant={c.lastCheckOk ? 'success' : 'destructive'}>
                        {c.lastCheckOk ? 'healthy' : 'check failed'}
                      </Badge>
                    )}
                  </div>
                </div>
                <p className="text-xs text-muted-foreground">
                  Last checked: {fmt(c.lastCheckedAt)}
                  {c.lastCheckMessage && <> — {c.lastCheckMessage}</>}
                  {c.rotatedAt && <> · rotated {fmt(c.rotatedAt)}</>}
                </p>
                {result && (
                  <p
                    role="status"
                    className={`text-xs ${result.ok ? 'text-green-600' : 'text-destructive'}`}
                  >
                    {result.message}
                  </p>
                )}
                <div className="flex gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={test.isPending}
                    onClick={async () => {
                      try {
                        const r = await test.mutateAsync(c.id)
                        setTestResult((p) => ({ ...p, [c.id]: r }))
                      } catch (e) {
                        setTestResult((p) => ({
                          ...p,
                          [c.id]: { ok: false, message: apiErrorMessage(e) },
                        }))
                      }
                    }}
                  >
                    Test connection
                  </Button>
                  {c.authType !== 'oauth' && (
                    <Button size="sm" variant="outline" onClick={() => setRotating(c)}>
                      Rotate credentials
                    </Button>
                  )}
                  <Button size="sm" variant="destructive" onClick={() => setDisconnecting(c)}>
                    Disconnect
                  </Button>
                </div>
              </CardContent>
            </Card>
          )
        })
      )}
      {providers && <ConnectDialog open={open} onOpenChange={setOpen} providers={providers} />}
      <RotateDialog
        key={rotating?.id}
        conn={rotating}
        provider={providers?.find((p) => p.provider === rotating?.provider)}
        onClose={() => setRotating(null)}
      />
      {disconnecting && (
        <Dialog open onOpenChange={(o) => !o && setDisconnecting(null)}>
          <DialogHeader>
            <DialogTitle>Disconnect “{disconnecting.name}”?</DialogTitle>
            <DialogDescription>
              The stored credential is destroyed and agents using this connection will
              stop being able to call its tools. Revoke the token at the provider too if
              it may have been exposed.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDisconnecting(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={async () => {
                await revoke.mutateAsync(disconnecting.id)
                setDisconnecting(null)
              }}
            >
              Disconnect
            </Button>
          </DialogFooter>
        </Dialog>
      )}
    </div>
  )
}

function History() {
  const [status, setStatus] = useState('')
  const [offset, setOffset] = useState(0)
  const { data, isLoading, error } = useToolExecutions({ status, offset, limit: 20 })
  if (isLoading) return <Loader2 className="h-5 w-5 animate-spin" />
  if (error) return <p role="alert" className="text-sm text-destructive">{apiErrorMessage(error)}</p>
  const items = data?.items ?? []
  return (
    <div className="space-y-3">
      <div className="max-w-xs">
        <Select
          aria-label="Filter by status"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value)
            setOffset(0)
          }}
        >
          <option value="">All statuses</option>
          {['succeeded', 'failed', 'denied', 'awaiting_approval', 'rejected', 'timeout'].map((s) => (
            <option key={s} value={s}>
              {s.replace('_', ' ')}
            </option>
          ))}
        </Select>
      </div>
      {items.length === 0 ? (
        <Card>
          <CardContent className="p-8 text-center text-sm text-muted-foreground">
            No tool executions yet. They appear here when agents call tools.
          </CardContent>
        </Card>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-sm">
            <thead className="bg-muted text-left text-xs">
              <tr>
                <th className="p-2">Tool</th>
                <th className="p-2">Status</th>
                <th className="p-2">Started</th>
                <th className="p-2">Duration</th>
                <th className="p-2">Attempts</th>
                <th className="p-2">Details</th>
              </tr>
            </thead>
            <tbody>
              {items.map((t) => (
                <tr key={t.id} className="border-t align-top">
                  <td className="p-2">
                    <div className="font-mono text-xs">{t.toolKey}</div>
                    <div className="text-xs text-muted-foreground">v{t.toolVersion}</div>
                  </td>
                  <td className="p-2">
                    <Badge variant={statusTone(t.status)}>{t.status.replace('_', ' ')}</Badge>
                  </td>
                  <td className="p-2 text-xs">{fmt(t.startedAt ?? t.createdAt)}</td>
                  <td className="p-2 text-xs">{t.durationMs != null ? `${t.durationMs} ms` : '—'}</td>
                  <td className="p-2 text-xs">{t.attempts}</td>
                  <td className="space-y-0.5 p-2 text-xs">
                    {t.errorCode && (
                      <div className="text-destructive">
                        {t.errorCode}: {t.error}
                      </div>
                    )}
                    {t.workflowExecutionId && (
                      <Link className="underline" to={`/executions/${t.workflowExecutionId}`}>
                        workflow run
                      </Link>
                    )}
                    {t.approvalId && (
                      <div>
                        <Link className="underline" to={`/approvals/${t.approvalId}`}>
                          approval
                        </Link>
                      </div>
                    )}
                    <details>
                      <summary className="cursor-pointer text-muted-foreground">input (sanitised)</summary>
                      <pre className="mt-1 max-w-xs overflow-x-auto rounded bg-muted p-1">
                        {JSON.stringify(t.inputMeta, null, 1)}
                      </pre>
                    </details>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="flex items-center justify-between text-xs text-muted-foreground">
        <span>{data?.total ?? 0} total</span>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 20))}>
            Previous
          </Button>
          <Button size="sm" variant="outline" disabled={offset + 20 >= (data?.total ?? 0)} onClick={() => setOffset(offset + 20)}>
            Next
          </Button>
        </div>
      </div>
    </div>
  )
}

export function ToolsPage({ initialTab = 'catalog' }: { initialTab?: Tab }) {
  const [tab, setTab] = useState<Tab>(initialTab)
  return (
    <div className="mx-auto max-w-5xl p-8">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">{initialTab === 'connections' ? 'Integrations' : 'Tools & integrations'}</h1>
          <p className="text-sm text-muted-foreground">
            Connect external services and control which tools agents may use.
          </p>
        </div>

      </div>
      <div role="tablist" className="mb-4 flex gap-1 border-b">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={tab === t.id}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${
              tab === t.id ? 'border-primary font-medium' : 'border-transparent text-muted-foreground'
            }`}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === 'catalog' && <Catalog />}
      {tab === 'connections' && <Connections />}
      {tab === 'history' && <History />}
    </div>
  )
}
