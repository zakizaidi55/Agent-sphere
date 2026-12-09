import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import {
  apiErrorMessage,
  useTriggerAction,
  useTriggers,
} from '@/features/automation/api'
import { SecretRevealDialog } from '@/features/automation/SecretRevealDialog'
import { describeSchedule } from '@/features/automation/schedule-form'
import {
  fmt,
  statusVariant,
  TriggerStateBadge,
} from '@/features/automation/TriggerBadges'
import { TriggerFormDialog } from '@/features/automation/TriggerFormDialog'
import type { TriggerRead, TriggerType } from '@/types/trigger'
import { Loader2, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

const FILTERS: { label: string; value: TriggerType | undefined }[] = [
  { label: 'All', value: undefined },
  { label: 'Schedules', value: 'schedule' },
  { label: 'Webhooks', value: 'webhook' },
  { label: 'Events', value: 'event' },
]

function TriggerSummary({ trigger }: { trigger: TriggerRead }) {
  if (trigger.type === 'schedule') {
    return (
      <div className="space-y-0.5 text-xs text-muted-foreground">
        <div>{describeSchedule(trigger.config)}</div>
        <div>
          Next run: <span className="text-foreground">{fmt(trigger.nextRunAt)}</span>
          {' · '}Last run: <span className="text-foreground">{fmt(trigger.lastRunAt)}</span>
          {trigger.lastRunStatus && (
            <Badge variant={statusVariant(trigger.lastRunStatus)} className="ml-1.5">
              {trigger.lastRunStatus}
            </Badge>
          )}
        </div>
      </div>
    )
  }
  if (trigger.type === 'webhook') {
    return (
      <div className="space-y-0.5 text-xs text-muted-foreground">
        <div className="font-mono">{trigger.webhook?.path}</div>
        <div>
          {(trigger.config.allowedMethods as string[] | undefined)?.join(', ') ?? 'POST'} ·{' '}
          {String(trigger.config.authMode ?? 'signature')} auth · Last delivery:{' '}
          {fmt(trigger.lastRunAt)}
        </div>
      </div>
    )
  }
  return (
    <div className="text-xs text-muted-foreground">
      On <span className="font-mono">{String(trigger.config.eventType)}</span> · Last fired:{' '}
      {fmt(trigger.lastRunAt)}
    </div>
  )
}

export function AutomationPage() {
  const [filter, setFilter] = useState<TriggerType | undefined>()
  const [dialogOpen, setDialogOpen] = useState(false)
  const [revealed, setRevealed] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const { data: triggers, isLoading, error } = useTriggers({ type: filter })
  const { mutate: act, isPending: acting } = useTriggerAction({
    onError: (e) => setActionError(apiErrorMessage(e)),
    onSuccess: () => setActionError(null),
  })

  return (
    <div className="mx-auto max-w-5xl p-8">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">Automation</h1>
          <p className="text-sm text-muted-foreground">
            Schedules, webhooks and event triggers that start published workflows
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link to="/workflows">
            <Button variant="outline">Workflows</Button>
          </Link>
          <Button onClick={() => setDialogOpen(true)}>
            <Plus className="h-4 w-4" />
            New trigger
          </Button>
        </div>
      </div>

      <div className="mb-4 flex gap-2">
        {FILTERS.map((f) => (
          <Button
            key={f.label}
            size="sm"
            variant={filter === f.value ? 'default' : 'outline'}
            onClick={() => setFilter(f.value)}
          >
            {f.label}
          </Button>
        ))}
      </div>

      {actionError && (
        <p role="alert" className="mb-3 text-sm text-destructive">
          {actionError}
        </p>
      )}
      {error && (
        <p role="alert" className="mb-3 text-sm text-destructive">
          {apiErrorMessage(error)}
        </p>
      )}
      {isLoading && (
        <div className="flex justify-center py-16">
          <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        </div>
      )}
      {!isLoading && triggers?.length === 0 && (
        <div className="rounded-lg border border-dashed p-16 text-center text-sm text-muted-foreground">
          No triggers yet. Create one here, or add a Schedule/Webhook Trigger node in a workflow and publish it.
        </div>
      )}

      <div className="flex flex-col gap-3">
        {triggers?.map((t) => (
          <Card key={t.id} data-trigger-name={t.name}>
            <CardContent className="flex items-start justify-between gap-4 p-4">
              <div className="min-w-0 space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <Link to={`/automation/${t.id}`} className="font-medium hover:underline">
                    {t.name}
                  </Link>
                  <Badge variant="outline">{t.type}</Badge>
                  <TriggerStateBadge state={t.state} reason={t.disabledReason} />
                  {t.source === 'node' && <Badge variant="secondary">from workflow node</Badge>}
                </div>
                <div className="text-xs text-muted-foreground">
                  Workflow:{' '}
                  <Link to={`/workflows/${t.workflowId}`} className="underline">
                    {t.workflowName ?? t.workflowId}
                  </Link>
                  {' · '}Runs: {t.runCount}
                </div>
                <TriggerSummary trigger={t} />
              </div>
              <div className="flex shrink-0 gap-2">
                {t.state === 'active' && t.type === 'schedule' && (
                  <Button size="sm" variant="outline" disabled={acting} onClick={() => act({ id: t.id, action: 'pause' })}>
                    Pause
                  </Button>
                )}
                {t.state === 'paused' && (
                  <Button size="sm" variant="outline" disabled={acting} onClick={() => act({ id: t.id, action: 'resume' })}>
                    Resume
                  </Button>
                )}
                {(t.state === 'disabled' || t.state === 'completed') && (
                  <Button size="sm" variant="outline" disabled={acting} onClick={() => act({ id: t.id, action: 'enable' })}>
                    Enable
                  </Button>
                )}
                {t.state !== 'disabled' && (
                  <Button size="sm" variant="outline" disabled={acting} onClick={() => act({ id: t.id, action: 'disable' })}>
                    Disable
                  </Button>
                )}
              </div>
            </CardContent>
          </Card>
        ))}
      </div>

      {dialogOpen && (
        <TriggerFormDialog
          open
          onClose={() => setDialogOpen(false)}
          onCreated={(created) => created.secret && setRevealed(created.secret)}
        />
      )}
      <SecretRevealDialog secret={revealed} onClose={() => setRevealed(null)} />
    </div>
  )
}
