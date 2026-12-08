import type { NodeExecutionStatus } from '@/types/execution'
import { create } from 'zustand'

interface RunHighlightState {
  /** Per-node visual status while/after a run animates across the
   * canvas. `null`/absent means "no highlight". */
  nodeStatuses: Record<string, NodeExecutionStatus>
  /** Edge ids currently rendered as "flowing" (React Flow's animated
   * dashed-line effect) to visualize progress moving along the graph. */
  activeEdgeIds: Set<string>

  setNodeStatus: (nodeId: string, status: NodeExecutionStatus) => void
  setActiveEdges: (edgeIds: string[]) => void
  clear: () => void
}

export const useRunHighlightStore = create<RunHighlightState>((set) => ({
  nodeStatuses: {},
  activeEdgeIds: new Set(),

  setNodeStatus: (nodeId, status) =>
    set((state) => ({
      nodeStatuses: { ...state.nodeStatuses, [nodeId]: status },
    })),

  setActiveEdges: (edgeIds) => set({ activeEdgeIds: new Set(edgeIds) }),

  clear: () => set({ nodeStatuses: {}, activeEdgeIds: new Set() }),
}))
