import {
  definitionToReactFlow,
  reactFlowToDefinition,
} from '@/features/workflows/rf-adapter'
import { WORKFLOW_SCHEMA_VERSION, type WorkflowDefinition } from '@/types/workflow'
import { describe, expect, it } from 'vitest'

const sampleDefinition: WorkflowDefinition = {
  schemaVersion: WORKFLOW_SCHEMA_VERSION,
  nodes: [
    {
      id: 'node_1',
      type: 'manual_trigger',
      name: 'Start',
      position: { x: 0, y: 0 },
      config: {},
      inputMapping: {},
      outputs: [{ key: 'triggeredAt', label: 'Triggered At' }],
    },
    {
      id: 'node_2',
      type: 'condition',
      name: 'Check',
      position: { x: 200, y: 0 },
      config: { field: 'input.score', operator: 'greater_than', value: '5' },
      inputMapping: {},
      outputs: [
        { key: 'true', label: 'True' },
        { key: 'false', label: 'False' },
      ],
    },
  ],
  edges: [
    {
      id: 'edge_1',
      source: 'node_1',
      target: 'node_2',
      sourceHandle: null,
      targetHandle: null,
    },
  ],
  variables: {},
}

describe('rf-adapter', () => {
  it('converts a workflow definition into React Flow nodes/edges', () => {
    const { nodes, edges } = definitionToReactFlow(sampleDefinition)
    expect(nodes).toHaveLength(2)
    expect(nodes[0]).toMatchObject({
      id: 'node_1',
      type: 'manual_trigger',
      position: { x: 0, y: 0 },
      data: { name: 'Start', nodeType: 'manual_trigger' },
    })
    expect(edges).toHaveLength(1)
    expect(edges[0]).toMatchObject({ id: 'edge_1', source: 'node_1', target: 'node_2' })
  })

  it('round-trips a definition through React Flow and back unchanged', () => {
    const { nodes, edges } = definitionToReactFlow(sampleDefinition)
    const roundTripped = reactFlowToDefinition(
      nodes,
      edges,
      WORKFLOW_SCHEMA_VERSION,
      sampleDefinition.variables,
    )
    expect(roundTripped).toEqual(sampleDefinition)
  })
})
