import { NODE_TYPE_METADATA, type WorkflowNodeType } from '@/types/workflow'
import type { NodeExecutionStatus } from '@/types/execution'
import type { Edge, Node } from '@xyflow/react'
import type {
  AnyWorkflowNode,
  WorkflowDefinition,
  WorkflowEdgeDefinition,
} from '@/types/workflow'

export interface WorkflowNodeData extends Record<string, unknown> {
  name: string
  nodeType: WorkflowNodeType
  config: unknown
  inputMapping: AnyWorkflowNode['inputMapping']
  /** Transient, client-only visual status set while/after a run animates
   * across the canvas. Never persisted. */
  runStatus?: NodeExecutionStatus
}

export type RFWorkflowNode = Node<WorkflowNodeData>

/** Converts the persisted workflow definition into React Flow's runtime
 * node/edge arrays for rendering on the canvas. */
export function definitionToReactFlow(definition: WorkflowDefinition): {
  nodes: RFWorkflowNode[]
  edges: Edge[]
} {
  const nodes: RFWorkflowNode[] = definition.nodes.map((node) => ({
    id: node.id,
    type: node.type,
    position: node.position,
    data: {
      name: node.name,
      nodeType: node.type,
      config: node.config,
      inputMapping: node.inputMapping,
    },
  }))

  const edges: Edge[] = definition.edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    sourceHandle: edge.sourceHandle ?? undefined,
    targetHandle: edge.targetHandle ?? undefined,
    label: edge.label,
  }))

  return { nodes, edges }
}

/** Converts React Flow's runtime nodes/edges back into the canonical,
 * persisted workflow definition shape. */
export function reactFlowToDefinition(
  nodes: RFWorkflowNode[],
  edges: Edge[],
  schemaVersion: WorkflowDefinition['schemaVersion'],
  variables?: Record<string, unknown>,
): WorkflowDefinition {
  const definitionNodes: AnyWorkflowNode[] = nodes.map((node) => {
    const nodeType = node.data.nodeType
    return {
      id: node.id,
      type: nodeType,
      name: node.data.name,
      position: node.position,
      config: node.data.config,
      inputMapping: node.data.inputMapping,
      outputs: NODE_TYPE_METADATA[nodeType].outputs,
    } as AnyWorkflowNode
  })

  const definitionEdges: WorkflowEdgeDefinition[] = edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    sourceHandle: edge.sourceHandle ?? null,
    target: edge.target,
    targetHandle: edge.targetHandle ?? null,
    label: typeof edge.label === 'string' ? edge.label : undefined,
  }))

  return {
    schemaVersion,
    nodes: definitionNodes,
    edges: definitionEdges,
    variables,
  }
}
