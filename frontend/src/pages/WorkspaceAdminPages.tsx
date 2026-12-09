import { usePermissions } from '@/app/usePermissions'
import { Skeleton } from '@/components/ui/skeleton'
import { apiErrorMessage, useWorkspace } from '@/features/workspace/api'
import { Activity, Danger, Members, Overview } from '@/pages/WorkspacePage'
import type { WorkspaceRead } from '@/types/workspace'

function Page({ title, subtitle, children }: { title: string; subtitle: string; children: (ws: WorkspaceRead) => React.ReactNode }) {
  const { data: ws, isLoading, error } = useWorkspace()
  return (
    <div className="mx-auto max-w-5xl space-y-5 p-4 md:p-8">
      <div>
        <h1 className="text-xl font-semibold">{title}</h1>
        <p className="text-sm text-muted-foreground">{subtitle}</p>
      </div>
      {isLoading && <div className="space-y-2" aria-busy="true"><Skeleton className="h-8 w-1/2" /><Skeleton className="h-40 w-full" /></div>}
      {error && <p role="alert" className="text-sm text-destructive">{apiErrorMessage(error)}</p>}
      {ws && children(ws)}
    </div>
  )
}

export function SettingsPage() {
  return (
    <Page title="Settings" subtitle="Workspace details, plan and administrative controls.">
      {(ws) => (
        <>
          <Overview ws={ws} />
          <section className="space-y-3 border-t pt-5">
            <h2 className="text-sm font-semibold text-destructive">Danger zone</h2>
            <Danger ws={ws} />
          </section>
        </>
      )}
    </Page>
  )
}

export function TeamPage() {
  return (
    <Page title="Team Members" subtitle="Members, roles and invitations.">
      {(ws) => <Members ws={ws} />}
    </Page>
  )
}

export function AuditLogsPage() {
  const { can, isLoading } = usePermissions()
  return (
    <Page title="Audit Logs" subtitle="An append-only record of administrative and security-relevant actions.">
      {() =>
        !isLoading && !can('audit:read') ? (
          <p role="alert" className="text-sm text-muted-foreground">Audit logs are available to workspace owners and admins.</p>
        ) : (
          <Activity />
        )
      }
    </Page>
  )
}
