import { describe, expect, it } from 'vitest'
import { assigneeLabel, dueLabel, isOverdue } from './helpers'

const now = new Date('2026-12-08T12:00:00Z').getTime()

describe('dueLabel', () => {
  it('handles no deadline, future and overdue', () => {
    expect(dueLabel(null, now)).toBe('No deadline')
    expect(dueLabel('2026-12-08T12:30:00Z', now)).toBe('Due in 30m')
    expect(dueLabel('2026-12-08T14:05:00Z', now)).toBe('Due in 2h 5m')
    expect(dueLabel('2026-12-08T09:00:00Z', now)).toBe('Overdue by 3h 0m')
    expect(dueLabel('2026-12-20T12:00:00Z', now)).toBe('Due in 12d')
  })
})

describe('isOverdue', () => {
  it('only flags pending requests past their due date', () => {
    expect(isOverdue({ dueAt: '2026-12-08T11:00:00Z', status: 'pending' }, now)).toBe(true)
    expect(isOverdue({ dueAt: '2026-12-08T11:00:00Z', status: 'approved' }, now)).toBe(false)
    expect(isOverdue({ dueAt: '2026-12-08T13:00:00Z', status: 'pending' }, now)).toBe(false)
    expect(isOverdue({ dueAt: null, status: 'pending' }, now)).toBe(false)
  })
})

describe('assigneeLabel', () => {
  it('describes users, roles and open assignment', () => {
    expect(assigneeLabel({ assignedUserIds: [], assignedRoles: [] })).toBe(
      'Anyone with approval permission',
    )
    expect(assigneeLabel({ assignedUserIds: ['u'], assignedRoles: ['admin'] })).toBe(
      '1 named approver(s) · role: admin',
    )
  })
})
