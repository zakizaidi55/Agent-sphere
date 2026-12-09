import { describeSchedule } from '@/features/automation/schedule-form'
import { BaseNode, NODE_TYPE_COLORS } from '@/features/workflows/nodes/BaseNode'
import type { WorkflowNodeData } from '@/features/workflows/rf-adapter'
import type {
  AIAgentConfig,
  ApiRequestConfig,
  ConditionConfig,
  DelayConfig,
  HumanApprovalConfig,
  ManualTriggerConfig,
  OutputConfig,
  ScheduleTriggerConfig,
  TransformDataConfig,
  WebhookTriggerConfig,
} from '@/types/workflow'
import type { NodeProps } from '@xyflow/react'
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
} from 'lucide-react'

type Props = NodeProps & { data: WorkflowNodeData }

export function ManualTriggerNode({ data, selected }: Props) {
  const config = data.config as ManualTriggerConfig
  return (
    <BaseNode
      icon={PlayCircle}
      color={NODE_TYPE_COLORS.manual_trigger}
      title={data.name}
      subtitle="Manual Trigger"
      selected={selected}
      showTargetHandle={false}
      runStatus={data.runStatus}
    >
      {config.description || 'Starts the workflow manually.'}
    </BaseNode>
  )
}

export function AIAgentNode({ data, selected }: Props) {
  const config = data.config as AIAgentConfig
  return (
    <BaseNode
      icon={Bot}
      color={NODE_TYPE_COLORS.ai_agent}
      title={data.name}
      subtitle="AI Agent"
      selected={selected}
      runStatus={data.runStatus}
    >
      <span className="text-muted-foreground">
        {config.agent_id
          ? `Managed agent · ${config.agent_version_number ? `v${config.agent_version_number}` : 'published'}`
          : config.model}
      </span>
    </BaseNode>
  )
}

export function ApiRequestNode({ data, selected }: Props) {
  const config = data.config as ApiRequestConfig
  return (
    <BaseNode
      icon={Send}
      color={NODE_TYPE_COLORS.api_request}
      title={data.name}
      subtitle="API Request"
      selected={selected}
      runStatus={data.runStatus}
    >
      <span className="font-mono text-[10px] text-muted-foreground">
        {config.method} {config.url || '(no URL set)'}
      </span>
    </BaseNode>
  )
}

export function ConditionNode({ data, selected }: Props) {
  const config = data.config as ConditionConfig
  return (
    <BaseNode
      icon={GitBranch}
      color={NODE_TYPE_COLORS.condition}
      title={data.name}
      subtitle="If / Else"
      selected={selected}
      runStatus={data.runStatus}
      outputHandles={[
        { id: 'true', label: 'True', top: 0 },
        { id: 'false', label: 'False', top: 22 },
      ]}
    >
      <span className="font-mono text-[10px] text-muted-foreground">
        {config.field
          ? `${config.field} ${config.operator} ${config.value}`
          : '(no condition set)'}
      </span>
    </BaseNode>
  )
}

export function HumanApprovalNode({ data, selected }: Props) {
  const config = data.config as HumanApprovalConfig
  return (
    <BaseNode
      icon={UserCheck}
      color={NODE_TYPE_COLORS.human_approval}
      title={data.name}
      subtitle="Human Approval"
      selected={selected}
      runStatus={data.runStatus}
      outputHandles={[
        { id: 'approved', label: 'Approved', top: 0 },
        { id: 'rejected', label: 'Rejected', top: 22 },
      ]}
    >
      <span className="text-muted-foreground">
        {config.approverRoles.length > 0
          ? config.approverRoles.join(', ')
          : (config.assigneeUserIds?.length ?? 0) > 0
            ? `${config.assigneeUserIds?.length} named approver(s)`
            : 'Anyone with approval permission'}
        {(config.requiredApprovals ?? 1) > 1 ? ` · ${config.requiredApprovals} approvals` : ''}
      </span>
    </BaseNode>
  )
}

export function OutputNode({ data, selected }: Props) {
  const config = data.config as OutputConfig
  return (
    <BaseNode
      icon={CheckCircle2}
      color={NODE_TYPE_COLORS.output}
      title={data.name}
      subtitle="Output"
      selected={selected}
      runStatus={data.runStatus}
      outputHandles={[]}
    >
      <span className="text-muted-foreground">Format: {config.format}</span>
    </BaseNode>
  )
}

export function ScheduleTriggerNode({ data, selected }: Props) {
  const config = data.config as ScheduleTriggerConfig
  return (
    <BaseNode
      icon={Clock}
      color={NODE_TYPE_COLORS.schedule_trigger}
      title={data.name}
      subtitle="Schedule Trigger"
      selected={selected}
      showTargetHandle={false}
      outputHandles={[]}
      runStatus={data.runStatus}
    >
      <span className="font-mono text-[10px] text-muted-foreground">
        {describeSchedule(data.config as Record<string, unknown>)} —{' '}
        {config.enabled ? 'enabled' : 'disabled'}
      </span>
    </BaseNode>
  )
}

export function WebhookTriggerNode({ data, selected }: Props) {
  const config = data.config as WebhookTriggerConfig
  return (
    <BaseNode
      icon={Webhook}
      color={NODE_TYPE_COLORS.webhook_trigger}
      title={data.name}
      subtitle="Webhook Trigger"
      selected={selected}
      showTargetHandle={false}
      outputHandles={[]}
      runStatus={data.runStatus}
    >
      <span className="text-muted-foreground">
        {(config.allowedMethods ?? ['POST']).join('/')} ·{' '}
        {config.authMode === 'secret' ? 'shared secret' : 'signed'} ·{' '}
        {config.enabled ? 'enabled' : 'disabled'}
      </span>
    </BaseNode>
  )
}

export function TransformDataNode({ data, selected }: Props) {
  const config = data.config as TransformDataConfig
  return (
    <BaseNode
      icon={Wand2}
      color={NODE_TYPE_COLORS.transform_data}
      title={data.name}
      subtitle="Transform Data"
      selected={selected}
      runStatus={data.runStatus}
    >
      <span className="font-mono text-[10px] text-muted-foreground">
        [{config.mode}] {config.expression || '(no expression set)'}
      </span>
    </BaseNode>
  )
}

export function DelayNode({ data, selected }: Props) {
  const config = data.config as DelayConfig
  return (
    <BaseNode
      icon={Timer}
      color={NODE_TYPE_COLORS.delay}
      title={data.name}
      subtitle="Delay"
      selected={selected}
      runStatus={data.runStatus}
    >
      <span className="text-muted-foreground">{config.durationSeconds}s</span>
    </BaseNode>
  )
}

export const nodeTypes = {
  manual_trigger: ManualTriggerNode,
  schedule_trigger: ScheduleTriggerNode,
  webhook_trigger: WebhookTriggerNode,
  ai_agent: AIAgentNode,
  api_request: ApiRequestNode,
  condition: ConditionNode,
  transform_data: TransformDataNode,
  delay: DelayNode,
  human_approval: HumanApprovalNode,
  output: OutputNode,
}
