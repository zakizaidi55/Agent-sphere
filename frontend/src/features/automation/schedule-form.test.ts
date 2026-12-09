import { defaultConfigForType } from '@/types/workflow'
import type { ScheduleTriggerConfig } from '@/types/workflow'
import { describe, expect, it } from 'vitest'
import {
  describeSchedule,
  isValidTimezone,
  normalizeScheduleConfig,
  validateScheduleConfig,
} from './schedule-form'

const base: ScheduleTriggerConfig = {
  scheduleType: 'cron',
  cronExpression: '0 9 * * MON',
  timezone: 'America/New_York',
  enabled: true,
}

describe('validateScheduleConfig', () => {
  it('accepts valid cron, interval and one-time schedules', () => {
    expect(validateScheduleConfig(base)).toEqual({})
    expect(
      validateScheduleConfig({ ...base, scheduleType: 'interval', intervalSeconds: 300 }),
    ).toEqual({})
    expect(
      validateScheduleConfig({ ...base, scheduleType: 'once', runAt: '2030-01-01T10:00' }),
    ).toEqual({})
  })

  it('rejects malformed input with field-level errors', () => {
    expect(validateScheduleConfig({ ...base, cronExpression: '* * * *' }).cronExpression).toMatch(
      /5 fields/,
    )
    expect(
      validateScheduleConfig({ ...base, scheduleType: 'interval', intervalSeconds: 10 })
        .intervalSeconds,
    ).toMatch(/at least 60/)
    expect(
      validateScheduleConfig({ ...base, scheduleType: 'interval', intervalSeconds: 90.5 })
        .intervalSeconds,
    ).toBeTruthy()
    expect(validateScheduleConfig({ ...base, scheduleType: 'once' }).runAt).toBeTruthy()
    expect(validateScheduleConfig({ ...base, timezone: 'Mars/Base' }).timezone).toBeTruthy()
    expect(
      validateScheduleConfig({ ...base, startDate: '2026-02-01', endDate: '2026-01-01' }).endDate,
    ).toBeTruthy()
  })

  it('validates IANA timezones', () => {
    expect(isValidTimezone('Europe/London')).toBe(true)
    expect(isValidTimezone('UTC')).toBe(true)
    expect(isValidTimezone('')).toBe(false)
    expect(isValidTimezone('Not/AZone')).toBe(false)
  })

  it('the builder default for a new schedule node is itself valid', () => {
    const config = defaultConfigForType('schedule_trigger')
    expect(validateScheduleConfig(config)).toEqual({})
  })
})

describe('normalizeScheduleConfig', () => {
  it('drops fields that do not apply to the selected type', () => {
    const out = normalizeScheduleConfig({
      ...base,
      scheduleType: 'interval',
      intervalSeconds: 600,
      cronExpression: '0 0 * * *',
      runAt: '2030-01-01T00:00',
    })
    expect(out).toEqual({
      scheduleType: 'interval',
      intervalSeconds: 600,
      timezone: 'America/New_York',
      enabled: true,
    })
  })

  it('keeps optional bounds and input data when present', () => {
    const out = normalizeScheduleConfig({
      ...base,
      startDate: '2026-01-01',
      endDate: '2026-12-31',
      inputData: { a: 1 },
    })
    expect(out.startDate).toBe('2026-01-01')
    expect(out.endDate).toBe('2026-12-31')
    expect(out.inputData).toEqual({ a: 1 })
  })
})

describe('describeSchedule', () => {
  it('summarises each schedule type', () => {
    expect(describeSchedule({ ...base })).toBe('Cron 0 9 * * MON (America/New_York)')
    expect(describeSchedule({ ...base, scheduleType: 'interval', intervalSeconds: 7200 })).toBe(
      'Every 2h',
    )
    expect(describeSchedule({ ...base, scheduleType: 'interval', intervalSeconds: 90 })).toBe(
      'Every 90s',
    )
    expect(describeSchedule({ ...base, scheduleType: 'once', runAt: '2030-01-01T10:00' })).toBe(
      'Once at 2030-01-01T10:00 (America/New_York)',
    )
  })
})
