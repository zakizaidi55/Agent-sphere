import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import {
  apiErrorMessage,
  previewSchedule,
  useCreateTrigger,
  useEventTypes,
  useUpdateTrigger,
} from '@/features/automation/api'
import {
  Field,
  ScheduleConfigFields,
  WebhookConfigFields,
} from '@/features/automation/ConfigFields'
import {
  defaultScheduleConfig,
  normalizeScheduleConfig,
  validateScheduleConfig,
} from '@/features/automation/schedule-form'
import { useWorkflows } from '@/features/workflows/api'
import type { SchedulePreview, TriggerRead, TriggerType, TriggerWithSecret } from '@/types/trigger'
import type { ScheduleTriggerConfig, WebhookTriggerConfig } from '@/types/workflow'
import { Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'

interface Props {
  open: boolean
  onClose: () => void
  /** When set, edits this (API-created) trigger instead of creating one. */
  trigger?: TriggerRead
  defaultWorkflowId?: string
  onCreated?: (trigger: TriggerWithSecret) => void
}

export function TriggerFormDialog({
  open,
  onClose,
  trigger,
  defaultWorkflowId,
  onCreated,
}: Props) {
  const editing = !!trigger
  const { data: workflows } = useWorkflows()
  const { data: eventTypes } = useEventTypes()
  const [type, setType] = useState<TriggerType>(trigger?.type ?? 'schedule')
  const [name, setName] = useState(trigger?.name ?? '')
  const [workflowId, setWorkflowId] = useState(trigger?.workflowId ?? defaultWorkflowId ?? '')
  const [schedule, setSchedule] = useState<ScheduleTriggerConfig>(
    trigger?.type === 'schedule'
      ? (trigger.config as unknown as ScheduleTriggerConfig)
      : defaultScheduleConfig(),
  )
  const [webhook, setWebhook] = useState<WebhookTriggerConfig>(
    trigger?.type === 'webhook'
      ? (trigger.config as unknown as WebhookTriggerConfig)
      : { allowedMethods: ['POST'], authMode: 'signature', enabled: true },
  )
  const [eventType, setEventType] = useState(
    (trigger?.config.eventType as string | undefined) ?? 'workflow.execution.completed',
  )
  const [filters, setFilters] = useState<Record<string, string>>(
    (trigger?.config.filters as Record<string, string> | undefined) ?? {},
  )
  const [preview, setPreview] = useState<SchedulePreview | null>(null)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const [formError, setFormError] = useState<string | null>(null)

  const { mutate: create, isPending: creating } = useCreateTrigger({
    onSuccess: (created) => {
      onCreated?.(created)
      onClose()
    },
    onError: (e) => setFormError(apiErrorMessage(e)),
  })
  const { mutate: update, isPending: updating } = useUpdateTrigger({
    onSuccess: () => onClose(),
    onError: (e) => setFormError(apiErrorMessage(e)),
  })

  const scheduleErrors = validateScheduleConfig(schedule)
  const scheduleInvalid = Object.keys(scheduleErrors).length > 0

  // Live preview (server-computed, DST-aware) for schedules.
  useEffect(() => {
    if (!open || type !== 'schedule' || scheduleInvalid) return
    let cancelled = false
    const handle = setTimeout(() => {
      previewSchedule(normalizeScheduleConfig(schedule) as unknown as Record<string, unknown>)
        .then((p) => !cancelled && (setPreview(p), setPreviewError(null)))
        .catch((e) => !cancelled && (setPreview(null), setPreviewError(apiErrorMessage(e))))
    }, 400)
    return () => {
      cancelled = true
      clearTimeout(handle)
    }
  }, [open, type, schedule, scheduleInvalid])

  const selectedEvent = eventTypes?.find((e) => e.type === eventType)

  function buildConfig(): Record<string, unknown> {
    if (type === 'schedule') return normalizeScheduleConfig(schedule) as unknown as Record<string, unknown>
    if (type === 'webhook') return webhook as unknown as Record<string, unknown>
    const clean = Object.fromEntries(Object.entries(filters).filter(([, v]) => v !== ''))
    return { eventType, filters: clean }
  }

  function submit() {
    setFormError(null)
    if (!name.trim()) return setFormError('Name is required')
    if (!editing && !workflowId) return setFormError('Choose a workflow')
    if (type === 'schedule' && scheduleInvalid) return setFormError('Fix the schedule errors first')
    if (type === 'webhook' && (webhook.allowedMethods ?? []).length === 0)
      return setFormError('Select at least one HTTP method')
    if (editing) update({ id: trigger.id, name: name.trim(), config: buildConfig() })
    else create({ workflowId, type, name: name.trim(), config: buildConfig() })
  }

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogHeader>
        <DialogTitle>{editing ? 'Edit trigger' : 'New trigger'}</DialogTitle>
        <DialogDescription>
          Triggers start the <em>published</em> version of a workflow.
        </DialogDescription>
      </DialogHeader>
      <div className="flex max-h-[65vh] flex-col gap-4 overflow-y-auto pr-1">
        <Field label="Name">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Nightly report" />
        </Field>
        {!editing && (
          <>
            <Field label="Workflow">
              <Select value={workflowId} onChange={(e) => setWorkflowId(e.target.value)}>
                <option value="">Select a workflow…</option>
                {workflows?.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name} {w.status !== 'published' ? '(not published)' : ''}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Trigger type">
              <Select value={type} onChange={(e) => setType(e.target.value as TriggerType)}>
                <option value="schedule">Schedule</option>
                <option value="webhook">Webhook</option>
                <option value="event">Internal event</option>
              </Select>
            </Field>
          </>
        )}

        {type === 'schedule' && (
          <>
            <ScheduleConfigFields config={schedule} onChange={setSchedule} showEnabled={!editing} />
            <div className="rounded-md border bg-muted/40 p-3 text-xs">
              <div className="mb-1 font-medium">Next runs</div>
              {!scheduleInvalid && previewError && (
                <p className="text-destructive">{previewError}</p>
              )}
              {(scheduleInvalid || (!previewError && !preview)) && (
                <p className="text-muted-foreground">
                  {scheduleInvalid ? 'Complete the schedule to preview.' : 'Calculating…'}
                </p>
              )}
              <ul className="space-y-0.5">
                {!scheduleInvalid && preview?.runs.map((r) => (
                  <li key={r.utc} className="font-mono">
                    {r.local}
                  </li>
                ))}
              </ul>
            </div>
          </>
        )}
        {type === 'webhook' && (
          <WebhookConfigFields config={webhook} onChange={setWebhook} showEnabled={!editing} />
        )}
        {type === 'event' && (
          <>
            <Field label="Event" hint={selectedEvent?.description}>
              <Select
                value={eventType}
                disabled={editing}
                onChange={(e) => {
                  setEventType(e.target.value)
                  setFilters({})
                }}
              >
                {eventTypes?.map((ev) => (
                  <option key={ev.type} value={ev.type}>
                    {ev.type}
                  </option>
                ))}
              </Select>
            </Field>
            {selectedEvent?.filterableFields.map((field) => (
              <Field key={field} label={`Only when ${field} equals (optional)`}>
                <Input
                  value={filters[field] ?? ''}
                  onChange={(e) => setFilters({ ...filters, [field]: e.target.value })}
                />
              </Field>
            ))}
            <p className="text-xs text-muted-foreground">
              A workflow never reacts to events produced by its own run chain, so event
              triggers cannot loop.
            </p>
          </>
        )}
        {formError && (
          <p role="alert" className="text-sm text-destructive">
            {formError}
          </p>
        )}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button onClick={submit} disabled={creating || updating}>
          {(creating || updating) && <Loader2 className="h-4 w-4 animate-spin" />}
          {editing ? 'Save changes' : 'Create trigger'}
        </Button>
      </DialogFooter>
    </Dialog>
  )
}
