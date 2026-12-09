import { Badge } from '@/components/ui/badge'
import type { TriggerState } from '@/types/trigger'

export function stateVariant(state: TriggerState) {
  if (state === 'active') return 'success' as const
  if (state === 'paused') return 'warning' as const
  return 'secondary' as const
}

export function TriggerStateBadge({
  state,
  reason,
}: {
  state: TriggerState
  reason?: string | null
}) {
  return (
    <Badge variant={stateVariant(state)} title={reason ?? undefined}>
      {state}
      {reason === 'auto_paused_failures' ? ' (auto, repeated failures)' : ''}
    </Badge>
  )
}

export function statusVariant(status?: string | null) {
  if (!status) return 'secondary' as const
  if (['enqueued', 'accepted', 'completed', 'duplicate'].includes(status)) return 'success' as const
  if (status.startsWith('skipped') || status === 'running' || status === 'queued' || status === 'retrying')
    return 'warning' as const
  return 'destructive' as const
}

export function fmt(ts?: string | null): string {
  return ts ? new Date(ts).toLocaleString() : '—'
}

export function absoluteWebhookUrl(path: string): string {
  return `${window.location.origin}${path}`
}
