import { useWorkflowEditorStore } from '@/features/workflows/editor-store'
import { beforeEach, describe, expect, it } from 'vitest'

describe('workflow editor store', () => {
  beforeEach(() => {
    useWorkflowEditorStore.getState().reset()
  })

  it('adds a node and marks the store dirty', () => {
    useWorkflowEditorStore.getState().addNode('ai_agent', { x: 10, y: 20 })
    const state = useWorkflowEditorStore.getState()
    expect(state.nodes).toHaveLength(1)
    expect(state.nodes[0].type).toBe('ai_agent')
    expect(state.isDirty).toBe(true)
    expect(state.selectedNodeId).toBe(state.nodes[0].id)
  })

  it('updates node config without affecting other nodes', () => {
    const { addNode } = useWorkflowEditorStore.getState()
    addNode('api_request', { x: 0, y: 0 })
    addNode('output', { x: 100, y: 0 })

    const [first, second] = useWorkflowEditorStore.getState().nodes
    useWorkflowEditorStore
      .getState()
      .updateNodeConfig(first.id, {
        ...(first.data.config as object),
        url: 'https://example.com',
      })

    const state = useWorkflowEditorStore.getState()
    expect((state.nodes[0].data.config as { url: string }).url).toBe(
      'https://example.com',
    )
    expect(state.nodes[1].id).toBe(second.id)
  })

  it('removes a node and any edges attached to it', () => {
    const { addNode, onConnect } = useWorkflowEditorStore.getState()
    addNode('manual_trigger', { x: 0, y: 0 })
    addNode('output', { x: 100, y: 0 })
    const [source, target] = useWorkflowEditorStore.getState().nodes
    onConnect({
      source: source.id,
      target: target.id,
      sourceHandle: null,
      targetHandle: null,
    })

    expect(useWorkflowEditorStore.getState().edges).toHaveLength(1)

    useWorkflowEditorStore.getState().removeNode(source.id)
    const state = useWorkflowEditorStore.getState()
    expect(state.nodes).toHaveLength(1)
    expect(state.edges).toHaveLength(0)
  })

  it('increments revision on every mutation so autosave can detect changes', () => {
    const before = useWorkflowEditorStore.getState().revision
    useWorkflowEditorStore.getState().addNode('output', { x: 0, y: 0 })
    const afterAdd = useWorkflowEditorStore.getState().revision
    expect(afterAdd).toBeGreaterThan(before)

    const nodeId = useWorkflowEditorStore.getState().nodes[0].id
    useWorkflowEditorStore.getState().updateNodeName(nodeId, 'Renamed')
    expect(useWorkflowEditorStore.getState().revision).toBeGreaterThan(afterAdd)
  })

  it('duplicates a node with a new id, offset position, and deep-cloned config', () => {
    const { addNode, duplicateNode } = useWorkflowEditorStore.getState()
    addNode('ai_agent', { x: 10, y: 20 })
    const original = useWorkflowEditorStore.getState().nodes[0]

    duplicateNode(original.id)

    const state = useWorkflowEditorStore.getState()
    expect(state.nodes).toHaveLength(2)
    const clone = state.nodes[1]
    expect(clone.id).not.toBe(original.id)
    expect(clone.position).toEqual({ x: 42, y: 52 })
    expect(clone.data.name).toBe(`${original.data.name} (copy)`)
    expect(clone.data.config).toEqual(original.data.config)
    expect(clone.data.config).not.toBe(original.data.config)
    expect(state.selectedNodeId).toBe(clone.id)
  })

  it('duplicating a non-existent node id is a no-op', () => {
    useWorkflowEditorStore.getState().addNode('output', { x: 0, y: 0 })
    const before = useWorkflowEditorStore.getState().nodes.length
    useWorkflowEditorStore.getState().duplicateNode('does-not-exist')
    expect(useWorkflowEditorStore.getState().nodes).toHaveLength(before)
  })

  it('undo reverses the last mutation and redo re-applies it', () => {
    const { addNode, undo, redo } = useWorkflowEditorStore.getState()
    addNode('manual_trigger', { x: 0, y: 0 })
    addNode('output', { x: 100, y: 0 })
    expect(useWorkflowEditorStore.getState().nodes).toHaveLength(2)

    undo()
    expect(useWorkflowEditorStore.getState().nodes).toHaveLength(1)

    undo()
    expect(useWorkflowEditorStore.getState().nodes).toHaveLength(0)

    // Nothing left to undo -- should be a safe no-op.
    undo()
    expect(useWorkflowEditorStore.getState().nodes).toHaveLength(0)

    redo()
    expect(useWorkflowEditorStore.getState().nodes).toHaveLength(1)

    redo()
    expect(useWorkflowEditorStore.getState().nodes).toHaveLength(2)

    // Nothing left to redo -- should be a safe no-op.
    redo()
    expect(useWorkflowEditorStore.getState().nodes).toHaveLength(2)
  })

  it('a new mutation after undo clears the redo stack', () => {
    const { addNode, undo, redo } = useWorkflowEditorStore.getState()
    addNode('manual_trigger', { x: 0, y: 0 })
    addNode('output', { x: 100, y: 0 })

    undo()
    expect(useWorkflowEditorStore.getState().nodes).toHaveLength(1)
    expect(useWorkflowEditorStore.getState().future).toHaveLength(1)

    addNode('ai_agent', { x: 50, y: 50 })
    expect(useWorkflowEditorStore.getState().future).toHaveLength(0)

    redo()
    expect(useWorkflowEditorStore.getState().nodes).toHaveLength(2)
  })
})
