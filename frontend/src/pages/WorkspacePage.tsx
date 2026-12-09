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
import { Textarea } from '@/components/ui/textarea'
import { WorkspaceSwitcher } from '@/components/workspace/WorkspaceSwitcher'
import {
  apiErrorMessage,
  useAuditLogs,
  useChangeMemberStatus,
  useChangeRole,
  useDeactivate,
  useDeleteWorkspace,
  useExtendInvitation,
  useInvitations,
  useInvite,
  useMembers,
  useReactivate,
  useRemoveMember,
  useRevokeInvitation,
  useTransferOwnership,
  useUpdateWorkspace,
  useWorkspace,
} from '@/features/workspace/api'
import { ROLES, canManage, isOwner } from '@/features/workspace/helpers'
import type { MemberRead, WorkspaceRead } from '@/types/workspace'
import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

type Tab = 'overview' | 'members' | 'activity' | 'danger'

export function Overview({ ws }: { ws: WorkspaceRead }) {
  const update = useUpdateWorkspace()
  const [name, setName] = useState(ws.name)
  const [description, setDescription] = useState(ws.description ?? '')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const editable = canManage(ws.role)
  return (
    <div className="space-y-4">
      <div className="grid gap-3 md:grid-cols-3">
        {[['Plan', ws.plan.name], ['Your role', ws.role], ['Members', String(ws.memberCount)]].map(([k, v]) => (
          <Card key={k}><CardContent className="p-4"><p className="text-xs text-muted-foreground">{k}</p><p className="font-medium">{v}</p></CardContent></Card>
        ))}
      </div>
      <form
        className="space-y-3"
        onSubmit={async (e) => {
          e.preventDefault()
          setMsg(null)
          try {
            await update.mutateAsync({ name, description })
            setMsg({ ok: true, text: 'Saved.' })
          } catch (err) {
            setMsg({ ok: false, text: apiErrorMessage(err) })
          }
        }}
      >
        <div className="space-y-1.5">
          <Label htmlFor="ws-name">Workspace name</Label>
          <Input id="ws-name" value={name} disabled={!editable} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="ws-desc">Description</Label>
          <Textarea id="ws-desc" value={description} disabled={!editable} onChange={(e) => setDescription(e.target.value)} />
        </div>
        <p className="text-xs text-muted-foreground">Identifier: <span className="font-mono">{ws.slug}</span> · created {new Date(ws.createdAt).toLocaleDateString()}</p>
        {msg && <p role={msg.ok ? 'status' : 'alert'} className={`text-sm ${msg.ok ? 'text-green-600' : 'text-destructive'}`}>{msg.text}</p>}
        {editable ? (
          <Button type="submit" disabled={update.isPending || !name.trim()}>Save changes</Button>
        ) : (
          <p className="text-xs text-muted-foreground">Only owners and admins can change workspace settings.</p>
        )}
      </form>
      <p className="text-sm">
        <Link className="underline" to="/usage">Usage &amp; quotas</Link> · <Link className="underline" to="/plans">Plans</Link>
      </p>
    </div>
  )
}

export function Members({ ws }: { ws: WorkspaceRead }) {
  const manage = canManage(ws.role)
  const { data: members, isLoading, error } = useMembers(ws.id)
  const { data: invitations } = useInvitations(manage)
  const invite = useInvite(ws.id)
  const changeRole = useChangeRole(ws.id)
  const changeStatus = useChangeMemberStatus(ws.id)
  const remove = useRemoveMember(ws.id)
  const revoke = useRevokeInvitation()
  const extend = useExtendInvitation()
  const transfer = useTransferOwnership()
  const [email, setEmail] = useState('')
  const [role, setRole] = useState('member')
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null)
  const [token, setToken] = useState<string | null>(null)
  const [removing, setRemoving] = useState<MemberRead | null>(null)
  const [transferTo, setTransferTo] = useState<MemberRead | null>(null)

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setNotice(null)
    try {
      await fn()
      setNotice({ ok: true, text: ok })
    } catch (e) {
      setNotice({ ok: false, text: apiErrorMessage(e) })
    }
  }

  if (isLoading) return <Loader2 className="h-5 w-5 animate-spin" />
  if (error) return <p role="alert" className="text-sm text-destructive">{apiErrorMessage(error)}</p>

  return (
    <div className="space-y-5">
      {notice && <p role={notice.ok ? 'status' : 'alert'} className={`text-sm ${notice.ok ? 'text-green-600' : 'text-destructive'}`}>{notice.text}</p>}
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full text-sm">
          <thead className="bg-muted text-left text-xs">
            <tr><th className="p-2">Member</th><th className="p-2">Role</th><th className="p-2">Status</th><th className="p-2 text-right">Actions</th></tr>
          </thead>
          <tbody>
            {members?.map((m) => (
              <tr key={m.id} className="border-t">
                <td className="p-2">{m.email}</td>
                <td className="p-2">
                  {manage && m.roleName !== 'owner' ? (
                    <Select
                      aria-label={`Role of ${m.email}`}
                      className="h-8 w-auto"
                      value={m.roleName}
                      onChange={(e) => run(() => changeRole.mutateAsync({ membershipId: m.id, roleName: e.target.value }), 'Role updated.')}
                    >
                      {ROLES.filter((r) => r !== 'owner').map((r) => <option key={r} value={r}>{r}</option>)}
                    </Select>
                  ) : (
                    <Badge variant="outline">{m.roleName}</Badge>
                  )}
                </td>
                <td className="p-2"><Badge variant={m.status === 'active' ? 'success' : 'secondary'}>{m.status}</Badge></td>
                <td className="space-x-1 p-2 text-right">
                  {manage && m.roleName !== 'owner' && (
                    <>
                      <Button size="sm" variant="outline" onClick={() => run(() => changeStatus.mutateAsync({ membershipId: m.id, status: m.status === 'active' ? 'suspended' : 'active' }), m.status === 'active' ? 'Member suspended.' : 'Member reactivated.')}>
                        {m.status === 'active' ? 'Suspend' : 'Reactivate'}
                      </Button>
                      <Button size="sm" variant="destructive" onClick={() => setRemoving(m)}>Remove</Button>
                    </>
                  )}
                  {isOwner(ws.role) && m.status === 'active' && m.roleName !== 'owner' && (
                    <Button size="sm" variant="outline" onClick={() => setTransferTo(m)}>Make owner</Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {manage && (
        <>
          <form
            className="flex flex-wrap items-end gap-2 rounded-lg border p-3"
            onSubmit={async (e) => {
              e.preventDefault()
              setToken(null)
              await run(async () => {
                const r = await invite.mutateAsync({ email, roleName: role })
                setToken(r.token)
                setEmail('')
              }, 'Invitation created.')
            }}
          >
            <div className="space-y-1.5">
              <Label htmlFor="inv-email">Invite by email</Label>
              <Input id="inv-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="inv-role">Role</Label>
              <Select id="inv-role" value={role} onChange={(e) => setRole(e.target.value)}>
                {ROLES.filter((r) => isOwner(ws.role) || r !== 'owner').map((r) => <option key={r} value={r}>{r}</option>)}
              </Select>
            </div>
            <Button type="submit" disabled={!email.trim() || invite.isPending}>Send invitation</Button>
          </form>
          {token && (
            <div className="rounded-md border border-amber-500/50 bg-amber-500/10 p-3 text-xs" data-testid="invite-token">
              No email is sent from AgentSphere yet. Share this one-time token with the invitee — it will not be shown again:
              <code className="mt-1 block break-all font-mono">{token}</code>
            </div>
          )}
          <div>
            <h3 className="mb-2 text-sm font-semibold">Invitations</h3>
            {invitations && invitations.length === 0 && <p className="text-xs text-muted-foreground">No invitations.</p>}
            <ul className="space-y-1.5 text-sm">
              {invitations?.map((i) => (
                <li key={i.id} className="flex flex-wrap items-center gap-2 rounded border p-2">
                  <span>{i.email}</span>
                  <Badge variant="outline">{i.roleName}</Badge>
                  <Badge variant={i.status === 'pending' ? 'warning' : 'secondary'}>{i.status}</Badge>
                  <span className="text-xs text-muted-foreground">expires {new Date(i.expiresAt).toLocaleDateString()}</span>
                  {(i.status === 'pending' || i.status === 'expired') && (
                    <span className="ml-auto space-x-1">
                      <Button size="sm" variant="outline" onClick={() => run(() => extend.mutateAsync({ id: i.id, days: 7 }), 'Invitation extended by 7 days.')}>Extend</Button>
                      {i.status === 'pending' && <Button size="sm" variant="outline" onClick={() => run(() => revoke.mutateAsync(i.id), 'Invitation revoked.')}>Revoke</Button>}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        </>
      )}

      {removing && (
        <Dialog open onOpenChange={(o) => !o && setRemoving(null)}>
          <DialogHeader>
            <DialogTitle>Remove {removing.email}?</DialogTitle>
            <DialogDescription>They lose access to this workspace immediately.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setRemoving(null)}>Cancel</Button>
            <Button variant="destructive" onClick={async () => { const m = removing; setRemoving(null); await run(() => remove.mutateAsync(m.id), 'Member removed.') }}>Remove member</Button>
          </DialogFooter>
        </Dialog>
      )}
      {transferTo && (
        <Dialog open onOpenChange={(o) => !o && setTransferTo(null)}>
          <DialogHeader>
            <DialogTitle>Transfer ownership to {transferTo.email}?</DialogTitle>
            <DialogDescription>They become the owner. You become an admin and can no longer deactivate, delete or transfer the workspace.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setTransferTo(null)}>Cancel</Button>
            <Button variant="destructive" onClick={async () => { const m = transferTo; setTransferTo(null); await run(() => transfer.mutateAsync(m.id), 'Ownership transferred.') }}>Transfer ownership</Button>
          </DialogFooter>
        </Dialog>
      )}
    </div>
  )
}

export function Activity() {
  const [prefix, setPrefix] = useState('')
  const [offset, setOffset] = useState(0)
  const { data, isLoading, error } = useAuditLogs({ action: prefix || undefined, limit: 20, offset }, true)
  return (
    <div className="space-y-3">
      <Select aria-label="Filter activity" className="w-auto" value={prefix} onChange={(e) => { setPrefix(e.target.value); setOffset(0) }}>
        <option value="">All activity</option>
        <option value="membership.">Members &amp; invitations</option>
        <option value="workspace.">Workspace</option>
        <option value="subscription.">Plan changes</option>
        <option value="quota.">Quota</option>
        <option value="usage.">Usage warnings</option>
      </Select>
      {isLoading && <Loader2 className="h-4 w-4 animate-spin" />}
      {error && <p role="alert" className="text-sm text-destructive">{apiErrorMessage(error)}</p>}
      {data && data.items.length === 0 && <p className="rounded border border-dashed p-6 text-center text-xs text-muted-foreground">No activity recorded.</p>}
      <ul className="space-y-1.5 text-xs">
        {data?.items.map((a) => (
          <li key={a.id} className="rounded border p-2">
            <span className="font-mono">{a.action}</span>{' '}
            <span className="text-muted-foreground">{new Date(a.createdAt).toLocaleString()}</span>
            {Object.keys(a.metadata ?? {}).length > 0 && <pre className="mt-1 overflow-x-auto rounded bg-muted p-1">{JSON.stringify(a.metadata)}</pre>}
          </li>
        ))}
      </ul>
      <div className="flex justify-end gap-2">
        <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 20))}>Previous</Button>
        <Button size="sm" variant="outline" disabled={offset + 20 >= (data?.total ?? 0)} onClick={() => setOffset(offset + 20)}>Next</Button>
      </div>
    </div>
  )
}

export function Danger({ ws }: { ws: WorkspaceRead }) {
  const deactivate = useDeactivate()
  const reactivate = useReactivate()
  const del = useDeleteWorkspace()
  const [mode, setMode] = useState<'deactivate' | 'delete' | null>(null)
  const [confirm, setConfirm] = useState('')
  const [err, setErr] = useState<string | null>(null)
  if (!isOwner(ws.role)) return <p className="text-sm text-muted-foreground">Only the workspace owner can deactivate or delete the workspace.</p>
  return (
    <div className="space-y-4">
      {ws.status === 'suspended' && (
        <div className="rounded-md border border-amber-500/50 bg-amber-500/10 p-3 text-sm">
          This workspace is deactivated: new work is rejected and members cannot use it.{' '}
          <Button size="sm" onClick={() => reactivate.mutate()}>Reactivate workspace</Button>
        </div>
      )}
      {ws.status === 'archived' && <p className="text-sm text-destructive">This workspace is archived (deleted). Its data is retained but it cannot be used.</p>}
      {ws.status === 'active' && (
        <>
          <Card><CardContent className="flex items-center justify-between gap-3 p-4">
            <div><p className="font-medium">Deactivate workspace</p><p className="text-xs text-muted-foreground">Reversible. Stops new executions, uploads and changes; data is kept.</p></div>
            <Button variant="outline" onClick={() => { setMode('deactivate'); setConfirm(''); setErr(null) }}>Deactivate…</Button>
          </CardContent></Card>
          <Card><CardContent className="flex items-center justify-between gap-3 p-4">
            <div><p className="font-medium">Delete workspace</p><p className="text-xs text-muted-foreground">Archives the workspace; it cannot be reopened from the app. Permanent purge is an operator task.</p></div>
            <Button variant="destructive" onClick={() => { setMode('delete'); setConfirm(''); setErr(null) }}>Delete…</Button>
          </CardContent></Card>
        </>
      )}
      {mode && (
        <Dialog open onOpenChange={(o) => !o && setMode(null)}>
          <DialogHeader>
            <DialogTitle>{mode === 'delete' ? 'Delete' : 'Deactivate'} “{ws.name}”?</DialogTitle>
            <DialogDescription>Type the workspace name to confirm.</DialogDescription>
          </DialogHeader>
          <Input aria-label="Confirm workspace name" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
          {err && <p role="alert" className="text-sm text-destructive">{err}</p>}
          <DialogFooter>
            <Button variant="outline" onClick={() => setMode(null)}>Cancel</Button>
            <Button
              variant="destructive"
              disabled={confirm !== ws.name}
              onClick={async () => {
                try {
                  await (mode === 'delete' ? del.mutateAsync(confirm) : deactivate.mutateAsync(confirm))
                  setMode(null)
                } catch (e) {
                  setErr(apiErrorMessage(e))
                }
              }}
            >
              {mode === 'delete' ? 'Delete workspace' : 'Deactivate workspace'}
            </Button>
          </DialogFooter>
        </Dialog>
      )}
    </div>
  )
}

export function WorkspacePage() {
  const { data: ws, isLoading, error } = useWorkspace()
  const [tab, setTab] = useState<Tab>('overview')
  if (isLoading) return <div className="p-8"><Loader2 className="h-5 w-5 animate-spin" /></div>
  if (error || !ws) return <div className="p-8"><p role="alert" className="text-sm text-destructive">{apiErrorMessage(error)}</p><WorkspaceSwitcher /></div>
  const tabs: { id: Tab; label: string }[] = [
    { id: 'overview', label: 'Overview' }, { id: 'members', label: 'Members' },
    ...(canManage(ws.role) ? [{ id: 'activity' as Tab, label: 'Activity' }] : []),
    { id: 'danger', label: 'Danger zone' },
  ]
  return (
    <div className="mx-auto max-w-5xl p-8">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{ws.name}</h1>
          <div className="mt-1 flex gap-2">
            <Badge variant={ws.status === 'active' ? 'success' : 'destructive'}>{ws.status}</Badge>
            <Badge variant="outline">{ws.plan.name} plan</Badge>
          </div>
        </div>
        <WorkspaceSwitcher />
      </div>
      <div role="tablist" className="mb-4 flex gap-1 border-b">
        {tabs.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${tab === t.id ? 'border-primary font-medium' : 'border-transparent text-muted-foreground'}`}
            onClick={() => setTab(t.id)}>{t.label}</button>
        ))}
      </div>
      {tab === 'overview' && <Overview ws={ws} />}
      {tab === 'members' && <Members ws={ws} />}
      {tab === 'activity' && <Activity />}
      {tab === 'danger' && <Danger ws={ws} />}
    </div>
  )
}
