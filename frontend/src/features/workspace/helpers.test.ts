import { describe, expect, it } from 'vitest'
import { parseQuotaIssue } from '@/lib/quota-events'
import type { ResourceUsage } from '@/types/workspace'
import { canManage, formatBytes, formatLimit, formatQuantity, isOwner, levelTone, sortWarnings, warningText } from './helpers'

const r = (over: Partial<ResourceUsage>): ResourceUsage => ({
  resource: 'workflow_executions', kind: 'monthly', used: 80, reserved: 0, limit: 100, remaining: 20, percent: 80, level: 'warning', ...over,
})

describe('workspace helpers', () => {
  it('formats limits and quantities', () => {
    expect(formatLimit('agents', null)).toBe('Unlimited')
    expect(formatLimit('agents', 1500)).toBe('1,500')
    expect(formatLimit('storage_bytes', 50 * 1024 * 1024)).toBe('50.0 MB')
    expect(formatQuantity('storage_bytes', 2048)).toBe('2.0 KB')
    expect(formatQuantity('tool_calls', 1234.4)).toBe('1,234')
    expect(formatBytes(3 * 1024 ** 3)).toBe('3.00 GB')
  })

  it('explains warning levels in words', () => {
    expect(warningText(r({}))).toBe('80% of workflow executions this month used (80 of 100).')
    expect(warningText(r({ resource: 'storage_bytes', used: 90 * 1024 * 1024, limit: 100 * 1024 * 1024, percent: 90, level: 'critical' })))
      .toContain('90% of document storage used (90.0 MB of 100.0 MB)')
    expect(warningText(r({ level: 'exceeded', percent: 100 }))).toContain('Limit reached for workflow executions this month')
    expect(warningText(r({ level: 'ok', percent: 10 }))).toBeNull()
    expect(warningText(r({ limit: null, percent: null, level: 'ok' }))).toBeNull()
  })

  it('orders warnings by severity and ignores ok', () => {
    const list = sortWarnings([
      r({ resource: 'a', level: 'warning' }), r({ resource: 'b', level: 'ok' }),
      r({ resource: 'c', level: 'exceeded' }), r({ resource: 'd', level: 'critical' }),
    ])
    expect(list.map((x) => x.resource)).toEqual(['c', 'd', 'a'])
    expect(levelTone('exceeded')).toBe('destructive')
    expect(levelTone('ok')).toBe('success')
  })

  it('role helpers mirror the backend roles', () => {
    expect(canManage('owner') && canManage('admin')).toBe(true)
    expect(canManage('member') || canManage('viewer')).toBe(false)
    expect(isOwner('owner') && !isOwner('admin')).toBe(true)
  })

  it('recognises structured quota rejections only', () => {
    const d = { code: 'quota_exceeded', message: 'Limit', resource: 'agents', current: 3, limit: 3 }
    expect(parseQuotaIssue(402, d)).toEqual(d)
    expect(parseQuotaIssue(423, { code: 'workspace_inactive', message: 'x' })).toBeTruthy()
    expect(parseQuotaIssue(500, d)).toBeNull()               // technical failures are not quota issues
    expect(parseQuotaIssue(402, 'Payment required')).toBeNull()
    expect(parseQuotaIssue(402, { code: 'something_else' })).toBeNull()
  })
})
