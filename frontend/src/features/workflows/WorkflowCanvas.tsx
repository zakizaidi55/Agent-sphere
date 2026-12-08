import {
  NODE_DRAG_DATA_FORMAT,
} from '@/features/workflows/NodeSidebar'
import { nodeTypes } from '@/features/workflows/nodes'
import { useWorkflowEditorStore } from '@/features/workflows/editor-store'
import { useRunHighlightStore } from '@/features/workflows/run-highlight-store'
import type { WorkflowNodeType } from '@/types/workflow'
import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  useReactFlow,
  type Connection,
  type IsValidConnection,
} from '@xyflow/react'
import { useCallback, useEffect, useRef } from 'react'

export function WorkflowCanvas() {
  const wrapperRef = useRef<HTMLDivElement>(null)
  const { screenToFlowPosition } = useReactFlow()

  const nodes = useWorkflowEditorStore((s) => s.nodes)
  const edges = useWorkflowEditorStore((s) => s.edges)
  const onNodesChange = useWorkflowEditorStore((s) => s.onNodesChange)
  const onEdgesChange = useWorkflowEditorStore((s) => s.onEdgesChange)
  const onConnect = useWorkflowEditorStore((s) => s.onConnect)
  const addNode = useWorkflowEditorStore((s) => s.addNode)
  const selectNode = useWorkflowEditorStore((s) => s.selectNode)
  const selectedNodeId = useWorkflowEditorStore((s) => s.selectedNodeId)
  const duplicateNode = useWorkflowEditorStore((s) => s.duplicateNode)
  const undo = useWorkflowEditorStore((s) => s.undo)
  const redo = useWorkflowEditorStore((s) => s.redo)
  const runNodeStatuses = useRunHighlightStore((s) => s.nodeStatuses)
  const runActiveEdgeIds = useRunHighlightStore((s) => s.activeEdgeIds)

  const handleConnect = useCallback(
    (connection: Connection) => onConnect(connection),
    [onConnect],
  )

  // Rejects self-loop connections (a node feeding directly back into
  // itself) -- the one connection shape that's never structurally valid
  // regardless of node type, since it can never resolve to a finite
  // execution order.
  const isValidConnection = useCallback<IsValidConnection>(
    (edgeOrConnection) => edgeOrConnection.source !== edgeOrConnection.target,
    [],
  )

  const handleDrop = useCallback(
    (event: React.DragEvent<HTMLDivElement>) => {
      event.preventDefault()
      const nodeType = event.dataTransfer.getData(
        NODE_DRAG_DATA_FORMAT,
      ) as WorkflowNodeType
      if (!nodeType) return
      const position = screenToFlowPosition({
        x: event.clientX,
        y: event.clientY,
      })
      addNode(nodeType, position)
    },
    [addNode, screenToFlowPosition],
  )

  const handleDragOver = useCallback((event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault()
    event.dataTransfer.dropEffect = 'move'
  }, [])

  // Keyboard shortcuts: undo/redo (Cmd/Ctrl+Z, Cmd/Ctrl+Shift+Z or
  // Cmd/Ctrl+Y) and duplicate the selected node (Cmd/Ctrl+D). Ignored
  // while focus is inside a text input/textarea (e.g. the config panel)
  // so these don't fight with normal text editing shortcuts.
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.isContentEditable)
      ) {
        return
      }
      const isModifier = event.metaKey || event.ctrlKey
      if (!isModifier) return

      if (event.key.toLowerCase() === 'z') {
        event.preventDefault()
        if (event.shiftKey) {
          redo()
        } else {
          undo()
        }
      } else if (event.key.toLowerCase() === 'y') {
        event.preventDefault()
        redo()
      } else if (event.key.toLowerCase() === 'd' && selectedNodeId) {
        event.preventDefault()
        duplicateNode(selectedNodeId)
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [undo, redo, duplicateNode, selectedNodeId])

  return (
    <div className="h-full w-full" ref={wrapperRef}>
      <ReactFlow
        nodes={nodes.map((node) => ({
          ...node,
          data: { ...node.data, runStatus: runNodeStatuses[node.id] },
        }))}
        edges={edges.map((edge) => ({
          ...edge,
          animated: runActiveEdgeIds.has(edge.id),
        }))}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={handleConnect}
        isValidConnection={isValidConnection}
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        onNodeClick={(_, node) => selectNode(node.id)}
        onPaneClick={() => selectNode(null)}
        multiSelectionKeyCode={['Meta', 'Shift', 'Control']}
        selectionKeyCode={['Shift']}
        fitView
        proOptions={{ hideAttribution: true }}
      >
        <Background gap={16} />
        <MiniMap pannable zoomable className="!bg-card" />
        <Controls />
      </ReactFlow>
    </div>
  )
}
