import type { ScheduleTriggerConfig, ScheduleType } from '@/types/workflow'

/** Matches backend `scheduler_min_interval_seconds` default. The server is
 * the source of truth and re-validates; this only gives instant feedback. */
export const MIN_INTERVAL_SECONDS = 60

export const COMMON_TIMEZONES = [
  'UTC',
  'America/New_York',
  'America/Chicago',
  'America/Los_Angeles',
  'America/Sao_Paulo',
  'Europe/London',
  'Europe/Berlin',
  'Asia/Kolkata',
  'Asia/Singapore',
  'Asia/Tokyo',
  'Australia/Sydney',
]

export function isValidTimezone(tz: string): boolean {
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: tz })
    return tz.trim().length > 0
  } catch {
    return false
  }
}

export interface ScheduleFormErrors {
  cronExpression?: string
  intervalSeconds?: string
  runAt?: string
  timezone?: string
  endDate?: string
}

export function validateScheduleConfig(
  config: ScheduleTriggerConfig,
): ScheduleFormErrors {
  const errors: ScheduleFormErrors = {}
  if (!isValidTimezone(config.timezone)) {
    errors.timezone = 'Unknown IANA timezone'
  }
  if (config.scheduleType === 'cron') {
    const fields = (config.cronExpression ?? '').trim().split(/\s+/).filter(Boolean)
    if (fields.length !== 5) {
      errors.cronExpression =
        'Cron needs 5 fields: minute hour day-of-month month day-of-week'
    }
  } else if (config.scheduleType === 'interval') {
    const seconds = config.intervalSeconds
    if (!Number.isInteger(seconds) || (seconds as number) < MIN_INTERVAL_SECONDS) {
      errors.intervalSeconds = `Interval must be a whole number of at least ${MIN_INTERVAL_SECONDS} seconds`
    }
  } else if (!config.runAt) {
    errors.runAt = 'Choose when the workflow should run'
  }
  if (config.startDate && config.endDate && config.endDate < config.startDate) {
    errors.endDate = 'End must not be before start'
  }
  return errors
}

export function defaultScheduleConfig(type: ScheduleType = 'cron'): ScheduleTriggerConfig {
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  return {
    scheduleType: type,
    cronExpression: type === 'cron' ? '0 9 * * *' : undefined,
    intervalSeconds: type === 'interval' ? 3600 : undefined,
    runAt: undefined,
    timezone: isValidTimezone(timezone) ? timezone : 'UTC',
    enabled: true,
  }
}

/** Drops fields that don't apply to the selected schedule type so we never
 * persist stale values from a previously selected type. */
export function normalizeScheduleConfig(
  config: ScheduleTriggerConfig,
): ScheduleTriggerConfig {
  const out: ScheduleTriggerConfig = {
    scheduleType: config.scheduleType,
    timezone: config.timezone,
    enabled: config.enabled,
  }
  if (config.scheduleType === 'cron') out.cronExpression = config.cronExpression?.trim()
  if (config.scheduleType === 'interval') out.intervalSeconds = config.intervalSeconds
  if (config.scheduleType === 'once') out.runAt = config.runAt
  if (config.startDate) out.startDate = config.startDate
  if (config.endDate) out.endDate = config.endDate
  if (config.inputData && Object.keys(config.inputData).length > 0) {
    out.inputData = config.inputData
  }
  return out
}

export function describeSchedule(config: Record<string, unknown>): string {
  const c = config as unknown as ScheduleTriggerConfig
  const tz = c.timezone ?? 'UTC'
  if (c.scheduleType === 'once') return `Once at ${c.runAt ?? '?'} (${tz})`
  if (c.scheduleType === 'interval') {
    const s = c.intervalSeconds ?? 0
    const label =
      s % 3600 === 0 ? `${s / 3600}h` : s % 60 === 0 ? `${s / 60}m` : `${s}s`
    return `Every ${label}`
  }
  return `Cron ${c.cronExpression ?? '?'} (${tz})`
}
