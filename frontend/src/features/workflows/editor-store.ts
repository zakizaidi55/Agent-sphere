import {
  definitionToReactFlow,
  reactFlowToDefinition,
  type RFWorkflowNode,
  type WorkflowNodeData,
} from '@/features/workflows/rf-adapter'
import {
  defaultConfigForType,
  NODE_TYPE_METADATA,
  WORKFLOW_SCHEMA_VERSION,
  type WorkflowDefinition,
  type WorkflowNodeType,
} from '@/types/workflow'
import {
  addEdge,
  applyEdgeChanges,
  applyNodeChanges,
  type Connection,
  type Edge,
  type EdgeChange,
  type NodeChange,
} from '@xyflow/react'
import { nanoid } from 'nanoid'
import { create } from 'zustand'

interface HistorySnapshot {
  nodes: RFWorkflowNode[]
  edges: Edge[]
}

const MAX_HISTORY = 50

/** Returns the `past`/`future` fields to merge into a `set()` call that
 * pushes the state *before* the in-progress mutation onto the undo
 * stack, and clears `future` (a new action invalidates any previously
 * undone redo path). */
function pushHistory(
  state: Pick<WorkflowEditorState, 'nodes' | 'edges' | 'past'>,
): Pick<WorkflowEditorState, 'past' | 'future'> {
  return {
    past: [...state.past, { nodes: state.nodes, edges: state.edges }].slice(
      -MAX_HISTORY,
    ),
    future: [],
  }
}

interface WorkflowEditorState {
  workflowId: string | null
  name: string
  description: string
  nodes: RFWorkflowNode[]
  edges: Edge[]
  selectedNodeId: string | null
  isDirty: boolean
  /** Incremented on every mutating action; used by autosave to detect
   * changes that occur while `isDirty` is already true (e.g. continued
   * node dragging). */
  revision: number

  loadDefinition: (
    workflowId: string,
    name: string,
    description: string,
    definition: WorkflowDefinition,
  ) => void
  reset: () => void
  setName: (name: string) => void
  setDescription: (description: string) => void
  onNodesChange: (changes: NodeChange[]) => void
  onEdgesChange: (changes: EdgeChange[]) => void
  onConnect: (connection: Connection) => void
  addNode: (type: WorkflowNodeType, position: { x: number; y: number }) => void
  updateNodeConfig: (nodeId: string, config: unknown) => void
  updateNodeName: (nodeId: string, name: string) => void
  updateInputMapping: (
    nodeId: string,
    mapping: WorkflowNodeData['inputMapping'],
  ) => void
  removeNode: (nodeId: string) => void
  duplicateNode: (nodeId: string) => void
  selectNode: (nodeId: string | null) => void
  past: HistorySnapshot[]
  future: HistorySnapshot[]
  undo: () => void
  redo: () => void
  toDefinition: () => WorkflowDefinition
  markSaved: () => void
}

export const useWorkflowEditorStore = create<WorkflowEditorState>(
  (set, get) => ({
    workflowId: null,
    name: 'Untitled workflow',
    description: '',
    nodes: [],
    edges: [],
    selectedNodeId: null,
    isDirty: false,
    revision: 0,
    past: [],
    future: [],

    loadDefinition: (workflowId, name, description, definition) => {
      const { nodes, edges } = definitionToReactFlow(definition)
      set({
        workflowId,
        name,
        description,
        nodes,
        edges,
        selectedNodeId: null,
        isDirty: false,
        past: [],
        future: [],
      })
    },

    reset: () =>
      set({
        workflowId: null,
        name: 'Untitled workflow',
        description: '',
        nodes: [],
        edges: [],
        selectedNodeId: null,
        isDirty: false,
        past: [],
        future: [],
      }),

    setName: (name) => set({ name, isDirty: true }),
    setDescription: (description) => set({ description, isDirty: true }),

    onNodesChange: (changes) =>
      set((state) => {
        // Only snapshot history on "settled" changes (selection, add,
        // remove, or the final frame of a drag) -- not every
        // intermediate pointermove frame of an in-progress drag, which
        // would otherwise make undo require dozens of steps to reverse
        // one drag.
        const isSettled = changes.some(
          (change) => change.type !== 'position' || change.dragging === false,
        )
        return {
          nodes: applyNodeChanges(changes, state.nodes) as RFWorkflowNode[],
          isDirty: true,
          ...(isSettled ? pushHistory(state) : null),
        }
      }),

    onEdgesChange: (changes) =>
      set((state) => ({
        edges: applyEdgeChanges(changes, state.edges),
        isDirty: true,
        ...pushHistory(state),
      })),

    onConnect: (connection) =>
      set((state) => ({
        edges: addEdge(
          { ...connection, id: `edge_${nanoid(8)}` },
          state.edges,
        ),
        isDirty: true,
        ...pushHistory(state),
      })),

    addNode: (type, position) => {
      const id = `node_${nanoid(8)}`
      const metadata = NODE_TYPE_METADATA[type]
      const newNode: RFWorkflowNode = {
        id,
        type,
        position,
        data: {
          name: metadata.label,
          nodeType: type,
          config: defaultConfigForType(type),
          inputMapping: {},
        },
      }
      set((state) => ({
        nodes: [...state.nodes, newNode],
        selectedNodeId: id,
        isDirty: true,
        revision: state.revision + 1,
        ...pushHistory(state),
      }))
    },

    updateNodeConfig: (nodeId, config) =>
      set((state) => ({
        nodes: state.nodes.map((node) =>
          node.id === nodeId
            ? { ...node, data: { ...node.data, config } }
            : node,
        ),
        isDirty: true,
        revision: state.revision + 1,
        ...pushHistory(state),
      })),

    updateNodeName: (nodeId, name) =>
      set((state) => ({
        nodes: state.nodes.map((node) =>
          node.id === nodeId ? { ...node, data: { ...node.data, name } } : node,
        ),
        isDirty: true,
        revision: state.revision + 1,
        ...pushHistory(state),
      })),

    updateInputMapping: (nodeId, mapping) =>
      set((state) => ({
        nodes: state.nodes.map((node) =>
          node.id === nodeId
            ? { ...node, data: { ...node.data, inputMapping: mapping } }
            : node,
        ),
        isDirty: true,
        revision: state.revision + 1,
        ...pushHistory(state),
      })),

    removeNode: (nodeId) =>
      set((state) => ({
        nodes: state.nodes.filter((node) => node.id !== nodeId),
        edges: state.edges.filter(
          (edge) => edge.source !== nodeId && edge.target !== nodeId,
        ),
        selectedNodeId:
          state.selectedNodeId === nodeId ? null : state.selectedNodeId,
        isDirty: true,
        revision: state.revision + 1,
        ...pushHistory(state),
      })),

    duplicateNode: (nodeId) =>
      set((state) => {
        const original = state.nodes.find((node) => node.id === nodeId)
        if (!original) return state
        const id = `node_${nanoid(8)}`
        const clone: RFWorkflowNode = {
          ...original,
          id,
          position: {
            x: original.position.x + 32,
            y: original.position.y + 32,
          },
          selected: false,
          data: {
            ...original.data,
            name: `${original.data.name} (copy)`,
            // Deep-clone config/inputMapping so editing the copy never
            // mutates the original node's objects.
            config: JSON.parse(JSON.stringify(original.data.config)),
            inputMapping: JSON.parse(
              JSON.stringify(original.data.inputMapping ?? {}),
            ),
          },
        }
        return {
          nodes: [...state.nodes, clone],
          selectedNodeId: id,
          isDirty: true,
          revision: state.revision + 1,
          ...pushHistory(state),
        }
      }),

    selectNode: (nodeId) => set({ selectedNodeId: nodeId }),

    undo: () =>
      set((state) => {
        if (state.past.length === 0) return state
        const previous = state.past[state.past.length - 1]
        return {
          nodes: previous.nodes,
          edges: previous.edges,
          past: state.past.slice(0, -1),
          future: [
            { nodes: state.nodes, edges: state.edges },
            ...state.future,
          ].slice(0, MAX_HISTORY),
          isDirty: true,
        }
      }),

    redo: () =>
      set((state) => {
        if (state.future.length === 0) return state
        const next = state.future[0]
        return {
          nodes: next.nodes,
          edges: next.edges,
          past: [...state.past, { nodes: state.nodes, edges: state.edges }].slice(
            -MAX_HISTORY,
          ),
          future: state.future.slice(1),
          isDirty: true,
        }
      }),

    toDefinition: () => {
      const { nodes, edges } = get()
      return reactFlowToDefinition(nodes, edges, WORKFLOW_SCHEMA_VERSION)
    },

    markSaved: () => set({ isDirty: false }),
  }),
)

// Dev/test-only escape hatch: exposes the store on `window` so Playwright
// E2E tests can drive store actions (e.g. `onConnect`) directly when a
// pixel-perfect UI drag is unreliable to simulate in headless Chromium
// (React Flow's tiny connection handles). Guarded by `import.meta.env.DEV`
// so Vite strips this entirely from production builds.
if (import.meta.env.DEV) {
  ;(
    window as unknown as {
      __agentSphereEditorStore?: typeof useWorkflowEditorStore
    }
  ).__agentSphereEditorStore = useWorkflowEditorStore
}
