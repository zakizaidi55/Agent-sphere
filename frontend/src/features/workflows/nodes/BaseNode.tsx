import { cn } from '@/lib/utils'
import type { NodeExecutionStatus } from '@/types/execution'
import type { WorkflowNodeType } from '@/types/workflow'
import { Handle, Position, type HandleProps } from '@xyflow/react'
import type { LucideIcon } from 'lucide-react'
import { Loader2 } from 'lucide-react'
import * as React from 'react'

export interface BaseNodeProps {
  icon: LucideIcon
  color: string
  title: string
  subtitle?: string
  selected?: boolean
  outputHandles?: { id: string; label: string; top: number }[]
  showTargetHandle?: boolean
  children?: React.ReactNode
  /** Transient execution status driving the "is this flow actually
   * moving" visual feedback (pulsing ring while running, colored ring
   * once settled). */
  runStatus?: NodeExecutionStatus
}

const NODE_WIDTH = 220

const RUN_STATUS_RING: Record<NodeExecutionStatus, string> = {
  pending: 'ring-2 ring-muted-foreground/40',
  running: 'ring-2 ring-amber-400 shadow-[0_0_0_4px_rgba(251,191,36,0.25)] animate-pulse',
  completed: 'ring-2 ring-[var(--success)]',
  failed: 'ring-2 ring-destructive',
  skipped: 'ring-2 ring-muted-foreground/30 opacity-60',
  waiting: 'ring-2 ring-pink-400 shadow-[0_0_0_4px_rgba(244,114,182,0.25)] animate-pulse',
}

export function BaseNode({
  icon: Icon,
  color,
  title,
  subtitle,
  selected,
  outputHandles,
  showTargetHandle = true,
  children,
  runStatus,
}: BaseNodeProps) {
  return (
    <div
      className={cn(
        'rounded-lg border bg-card shadow-sm transition-all',
        runStatus ? RUN_STATUS_RING[runStatus] : selected ? 'ring-2 ring-ring' : 'border-border',
      )}
      style={{ width: NODE_WIDTH }}
    >
      {showTargetHandle && (
        <Handle
          type="target"
          position={Position.Left}
          className="!h-3 !w-3 !border-2 !bg-background"
        />
      )}

      <div className="flex items-center gap-2 border-b px-3 py-2">
        <span
          className="flex h-6 w-6 shrink-0 items-center justify-center rounded"
          style={{ backgroundColor: color }}
        >
          {runStatus === 'running' ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-white" />
          ) : (
            <Icon className="h-3.5 w-3.5 text-white" />
          )}
        </span>
        <div className="min-w-0">
          <p className="truncate text-xs font-semibold leading-tight">
            {title}
          </p>
          {subtitle && (
            <p className="truncate text-[10px] text-muted-foreground leading-tight">
              {subtitle}
            </p>
          )}
        </div>
      </div>

      {children && <div className="px-3 py-2 text-xs">{children}</div>}

      {outputHandles && outputHandles.length > 0 ? (
        <div className="relative">
          {outputHandles.map((handle) => (
            <React.Fragment key={handle.id}>
              <div
                className="flex items-center justify-end px-3 py-1 text-[10px] text-muted-foreground"
              >
                {handle.label}
              </div>
              <Handle
                id={handle.id}
                type="source"
                position={Position.Right}
                style={{ top: handle.top }}
                className="!h-3 !w-3 !border-2 !bg-background"
              />
            </React.Fragment>
          ))}
        </div>
      ) : (
        <Handle
          type="source"
          position={Position.Right}
          className="!h-3 !w-3 !border-2 !bg-background"
        />
      )}
    </div>
  )
}

export const NODE_TYPE_COLORS: Record<WorkflowNodeType, string> = {
  manual_trigger: '#6366f1',
  schedule_trigger: '#4f46e5',
  webhook_trigger: '#4338ca',
  ai_agent: '#8b5cf6',
  api_request: '#0ea5e9',
  condition: '#f59e0b',
  transform_data: '#14b8a6',
  delay: '#64748b',
  human_approval: '#ec4899',
  output: '#22c55e',
}

export type NoopHandleProps = HandleProps
