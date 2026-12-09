import type { ApprovalStatus, ApprovalSummary } from '@/types/approval'

export function approvalStatusVariant(status: ApprovalStatus) {
  if (status === 'approved') return 'success' as const
  if (status === 'rejected') return 'destructive' as const
  if (status === 'pending') return 'warning' as const
  return 'secondary' as const
}

export function fmtDate(ts?: string | null): string {
  return ts ? new Date(ts).toLocaleString() : '—'
}

/** "in 2h 5m" / "3h ago" style label for due dates. */
export function dueLabel(dueAt?: string | null, now: number = Date.now()): string {
  if (!dueAt) return 'No deadline'
  const diff = new Date(dueAt).getTime() - now
  const abs = Math.abs(diff)
  const mins = Math.round(abs / 60_000)
  const text =
    mins < 60 ? `${mins}m` : mins < 60 * 48 ? `${Math.floor(mins / 60)}h ${mins % 60}m` : `${Math.round(mins / 1440)}d`
  return diff >= 0 ? `Due in ${text}` : `Overdue by ${text}`
}

export function isOverdue(a: Pick<ApprovalSummary, 'dueAt' | 'status'>, now: number = Date.now()): boolean {
  return a.status === 'pending' && !!a.dueAt && new Date(a.dueAt).getTime() < now
}

export function assigneeLabel(a: Pick<ApprovalSummary, 'assignedUserIds' | 'assignedRoles'>): string {
  const parts: string[] = []
  if (a.assignedUserIds.length) parts.push(`${a.assignedUserIds.length} named approver(s)`)
  if (a.assignedRoles.length) parts.push(`role: ${a.assignedRoles.join(', ')}`)
  return parts.length ? parts.join(' · ') : 'Anyone with approval permission'
}

export const EVENT_LABELS: Record<string, string> = {
  created: 'Request created',
  approve: 'Approved',
  reject: 'Rejected',
  comment: 'Comment',
  cancelled: 'Cancelled',
  expired: 'Expired',
  expiring_soon: 'Expiring soon',
}
