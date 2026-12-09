import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import {
  COMMON_TIMEZONES,
  defaultScheduleConfig,
  validateScheduleConfig,
} from '@/features/automation/schedule-form'
import type {
  HttpMethod,
  ScheduleTriggerConfig,
  ScheduleType,
  WebhookAuthMode,
  WebhookTriggerConfig,
} from '@/types/workflow'
import { useState } from 'react'

export function Field({
  label,
  error,
  hint,
  children,
}: {
  label: string
  error?: string
  hint?: string
  children: React.ReactNode
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label className="text-xs text-muted-foreground">{label}</Label>
      {children}
      {hint && !error && <p className="text-xs text-muted-foreground">{hint}</p>}
      {error && (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      )}
    </div>
  )
}

const SCHEDULE_TYPE_LABELS: Record<ScheduleType, string> = {
  cron: 'Cron expression',
  interval: 'Recurring interval',
  once: 'One time',
}

/** Shared by the workflow builder's Schedule Trigger panel and the
 * Automation create/edit dialog so both enforce identical rules. */
export function ScheduleConfigFields({
  config,
  onChange,
  showEnabled = true,
}: {
  config: ScheduleTriggerConfig
  onChange: (config: ScheduleTriggerConfig) => void
  showEnabled?: boolean
}) {
  const errors = validateScheduleConfig(config)
  const type = config.scheduleType ?? 'cron'
  return (
    <>
      <Field label="Schedule type">
        <Select
          value={type}
          onChange={(e) => {
            const next = e.target.value as ScheduleType
            const base = defaultScheduleConfig(next)
            onChange({
              ...config,
              scheduleType: next,
              cronExpression: base.cronExpression,
              intervalSeconds: base.intervalSeconds,
              runAt: undefined,
            })
          }}
        >
          {(Object.keys(SCHEDULE_TYPE_LABELS) as ScheduleType[]).map((t) => (
            <option key={t} value={t}>
              {SCHEDULE_TYPE_LABELS[t]}
            </option>
          ))}
        </Select>
      </Field>

      {type === 'cron' && (
        <Field
          label="Cron expression"
          error={errors.cronExpression}
          hint="minute hour day-of-month month day-of-week, e.g. 0 9 * * MON"
        >
          <Input
            value={config.cronExpression ?? ''}
            onChange={(e) => onChange({ ...config, cronExpression: e.target.value })}
            placeholder="0 9 * * MON"
          />
        </Field>
      )}
      {type === 'interval' && (
        <Field label="Every (seconds)" error={errors.intervalSeconds}>
          <Input
            type="number"
            min={60}
            value={config.intervalSeconds ?? ''}
            onChange={(e) =>
              onChange({
                ...config,
                intervalSeconds: e.target.value === '' ? undefined : Number(e.target.value),
              })
            }
          />
        </Field>
      )}
      {type === 'once' && (
        <Field
          label="Run at (local time in the timezone below)"
          error={errors.runAt}
        >
          <Input
            type="datetime-local"
            value={config.runAt ?? ''}
            onChange={(e) =>
              onChange({ ...config, runAt: e.target.value || undefined })
            }
          />
        </Field>
      )}

      <Field label="Timezone" error={errors.timezone} hint="Daylight-saving changes follow this IANA zone.">
        <Input
          list="agentsphere-timezones"
          value={config.timezone}
          onChange={(e) => onChange({ ...config, timezone: e.target.value })}
          placeholder="UTC"
        />
        <datalist id="agentsphere-timezones">
          {COMMON_TIMEZONES.map((tz) => (
            <option key={tz} value={tz} />
          ))}
        </datalist>
      </Field>

      {type !== 'once' && (
        <div className="grid grid-cols-2 gap-3">
          <Field label="Start date (optional)">
            <Input
              type="date"
              value={config.startDate ?? ''}
              onChange={(e) =>
                onChange({ ...config, startDate: e.target.value || undefined })
              }
            />
          </Field>
          <Field label="End date (optional)" error={errors.endDate}>
            <Input
              type="date"
              value={config.endDate ?? ''}
              onChange={(e) =>
                onChange({ ...config, endDate: e.target.value || undefined })
              }
            />
          </Field>
        </div>
      )}

      {showEnabled && (
        <Field label="Initial state">
          <Select
            value={config.enabled ? 'true' : 'false'}
            onChange={(e) => onChange({ ...config, enabled: e.target.value === 'true' })}
          >
            <option value="true">Enabled</option>
            <option value="false">Disabled</option>
          </Select>
        </Field>
      )}
    </>
  )
}

const ALL_METHODS: HttpMethod[] = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']

export function parseSchemaText(
  text: string,
): { schema?: Record<string, unknown>; error?: string } {
  if (!text.trim()) return {}
  try {
    const parsed: unknown = JSON.parse(text)
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
      return { error: 'Schema must be a JSON object' }
    }
    return { schema: parsed as Record<string, unknown> }
  } catch {
    return { error: 'Schema is not valid JSON' }
  }
}

export function WebhookConfigFields({
  config,
  onChange,
  showEnabled = true,
}: {
  config: WebhookTriggerConfig
  onChange: (config: WebhookTriggerConfig) => void
  showEnabled?: boolean
}) {
  const [schemaText, setSchemaText] = useState(
    config.payloadSchema ? JSON.stringify(config.payloadSchema, null, 2) : '',
  )
  const [schemaError, setSchemaError] = useState<string | undefined>()
  const methods = config.allowedMethods ?? ['POST']

  return (
    <>
      <Field label="Allowed HTTP methods">
        <div className="flex flex-wrap gap-3 text-sm">
          {ALL_METHODS.map((m) => (
            <label key={m} className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={methods.includes(m)}
                onChange={(e) => {
                  const next = e.target.checked
                    ? [...methods, m]
                    : methods.filter((x) => x !== m)
                  onChange({ ...config, allowedMethods: next })
                }}
              />
              {m}
            </label>
          ))}
        </div>
        {methods.length === 0 && (
          <p role="alert" className="text-xs text-destructive">
            Select at least one method
          </p>
        )}
      </Field>
      <Field
        label="Authentication"
        hint="HMAC signatures include a timestamp and cannot be replayed."
      >
        <Select
          value={config.authMode ?? 'signature'}
          onChange={(e) =>
            onChange({ ...config, authMode: e.target.value as WebhookAuthMode })
          }
        >
          <option value="signature">HMAC-SHA256 signature (recommended)</option>
          <option value="secret">Shared secret header</option>
        </Select>
      </Field>
      <Field
        label="Rate limit per minute (optional)"
        hint="Defaults to the platform limit."
      >
        <Input
          type="number"
          min={1}
          max={6000}
          value={config.rateLimitPerMinute ?? ''}
          onChange={(e) =>
            onChange({
              ...config,
              rateLimitPerMinute: e.target.value === '' ? undefined : Number(e.target.value),
            })
          }
        />
      </Field>
      <Field
        label="Payload JSON Schema (optional)"
        error={schemaError}
        hint="Requests that don't match are rejected with 422."
      >
        <Textarea
          rows={5}
          className="font-mono text-xs"
          value={schemaText}
          placeholder='{"type":"object","required":["id"]}'
          onChange={(e) => {
            setSchemaText(e.target.value)
            const { schema, error } = parseSchemaText(e.target.value)
            setSchemaError(error)
            if (!error) onChange({ ...config, payloadSchema: schema })
          }}
        />
      </Field>
      {showEnabled && (
        <Field label="Initial state">
          <Select
            value={config.enabled ? 'true' : 'false'}
            onChange={(e) => onChange({ ...config, enabled: e.target.value === 'true' })}
          >
            <option value="true">Enabled</option>
            <option value="false">Disabled</option>
          </Select>
        </Field>
      )}
    </>
  )
}
