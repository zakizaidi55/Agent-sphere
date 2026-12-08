import { NODE_TYPE_COLORS } from '@/features/workflows/nodes/BaseNode'
import { NODE_TYPE_METADATA, type WorkflowNodeType } from '@/types/workflow'
import {
  Bot,
  CheckCircle2,
  Clock,
  GitBranch,
  PlayCircle,
  Send,
  Timer,
  UserCheck,
  Webhook,
  Wand2,
  type LucideIcon,
} from 'lucide-react'
import * as React from 'react'

const ICONS: Record<WorkflowNodeType, LucideIcon> = {
  manual_trigger: PlayCircle,
  schedule_trigger: Clock,
  webhook_trigger: Webhook,
  ai_agent: Bot,
  api_request: Send,
  condition: GitBranch,
  transform_data: Wand2,
  delay: Timer,
  human_approval: UserCheck,
  output: CheckCircle2,
}

const NODE_CATEGORIES: { label: string; types: WorkflowNodeType[] }[] = [
  { label: 'Triggers', types: ['manual_trigger', 'schedule_trigger', 'webhook_trigger'] },
  { label: 'AI Agents', types: ['ai_agent'] },
  { label: 'Logic', types: ['condition'] },
  { label: 'Integrations', types: ['api_request'] },
  { label: 'Data', types: ['transform_data'] },
  { label: 'Human Approval', types: ['human_approval'] },
  { label: 'Utilities', types: ['delay'] },
  { label: 'Output', types: ['output'] },
]

export const NODE_DRAG_DATA_FORMAT = 'application/agentsphere-node-type'

export function NodeSidebar() {
  const [search, setSearch] = React.useState('')

  const onDragStart = (
    event: React.DragEvent<HTMLDivElement>,
    nodeType: WorkflowNodeType,
  ) => {
    event.dataTransfer.setData(NODE_DRAG_DATA_FORMAT, nodeType)
    event.dataTransfer.effectAllowed = 'move'
  }

  const query = search.trim().toLowerCase()
  const visibleCategories = NODE_CATEGORIES.map((category) => ({
    ...category,
    types: category.types.filter((type) => {
      if (!query) return true
      const metadata = NODE_TYPE_METADATA[type]
      return (
        metadata.label.toLowerCase().includes(query) ||
        metadata.description.toLowerCase().includes(query)
      )
    }),
  })).filter((category) => category.types.length > 0)

  return (
    <aside className="flex h-full w-64 shrink-0 flex-col border-r bg-background">
      <div className="border-b px-4 py-3">
        <h2 className="text-sm font-semibold">Nodes</h2>
        <p className="mb-2 text-xs text-muted-foreground">
          Drag a node onto the canvas
        </p>
        <input
          type="text"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Search nodes..."
          className="w-full rounded-md border bg-background px-2 py-1 text-xs"
        />
      </div>
      <div className="flex flex-col gap-4 overflow-y-auto p-3">
        {visibleCategories.length === 0 && (
          <p className="text-xs text-muted-foreground">No matching nodes.</p>
        )}
        {visibleCategories.map((category) => (
          <div key={category.label} className="flex flex-col gap-2">
            <h3 className="px-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
              {category.label}
            </h3>
            {category.types.map((type) => {
              const Icon = ICONS[type]
              const metadata = NODE_TYPE_METADATA[type]
              return (
                <div
                  key={type}
                  draggable
                  onDragStart={(event) => onDragStart(event, type)}
                  className="flex cursor-grab items-start gap-2 rounded-md border bg-card p-2 shadow-sm transition-colors hover:bg-accent active:cursor-grabbing"
                >
                  <span
                    className="flex h-7 w-7 shrink-0 items-center justify-center rounded"
                    style={{ backgroundColor: NODE_TYPE_COLORS[type] }}
                  >
                    <Icon className="h-4 w-4 text-white" />
                  </span>
                  <div className="min-w-0">
                    <p className="text-xs font-medium">{metadata.label}</p>
                    <p className="truncate text-[11px] text-muted-foreground">
                      {metadata.description}
                    </p>
                  </div>
                </div>
              )
            })}
          </div>
        ))}
      </div>
    </aside>
  )
}
