import type { AgentKbDraft } from '@/types/knowledge'
import type { AgentToolDraft } from '@/types/tools'
import type { AgentVersionConfig, AgentVersionRead } from '@/types/agent'
import type { AgentFormInput } from '@/features/agents/form-schema'
import { buildKnowledgePayload } from '@/features/knowledge/helpers'
import { formatList } from '@/features/tools/helpers'

type Cfg = Record<string, unknown>
const asRecord = (v: unknown): Cfg => (v && typeof v === 'object' ? (v as Cfg) : {})

/** Stored version -> editable tool drafts (inverse of `buildToolPayload`). */
export function toolDraftsFromVersion(v: AgentVersionRead): AgentToolDraft[] {
  return v.tools
    .filter((t) => !!t.tool_key)
    .map((t) => {
      const cfg = asRecord(t.configuration)
      const settings: Record<string, string> = {}
      for (const [k, val] of Object.entries(asRecord(cfg.settings))) {
        if (Array.isArray(val)) settings[k] = formatList(val)
        else if (val === true) settings[k] = 'true'
      }
      const approval = asRecord(cfg.approval)
      const limits = asRecord(cfg.limits)
      return {
        toolKey: t.tool_key as string,
        access: t.permissions.includes('write') ? 'read_write' : 'read_only',
        connectionId: typeof cfg.connectionId === 'string' ? cfg.connectionId : '',
        settings,
        approvalMode: (approval.mode as AgentToolDraft['approvalMode']) ?? '',
        approverRoles: formatList(approval.approverRoles),
        maxCalls: limits.maxCalls != null ? String(limits.maxCalls) : '',
        timeoutSeconds: limits.timeoutSeconds != null ? String(limits.timeoutSeconds) : '',
      }
    })
}

export function kbDraftsFromVersion(v: AgentVersionRead): AgentKbDraft[] {
  return v.knowledge_bases.map((kb) => {
    const cfg = asRecord(kb.retrieval_configuration)
    return {
      knowledgeBaseId: kb.knowledge_base_id,
      topK: cfg.topK != null ? String(cfg.topK) : '',
      similarityThreshold: cfg.similarityThreshold != null ? String(cfg.similarityThreshold) : '',
    }
  })
}

export const autoRetrieveFromVersion = (v: AgentVersionRead): boolean => asRecord(v.configuration).autoRetrieve !== false

export function formValuesFromVersion(v: AgentVersionRead): AgentFormInput {
  return {
    name: '',
    description: '',
    role: v.role ?? 'assistant',
    system_prompt: v.system_prompt,
    user_prompt: String(asRecord(v.configuration).user_prompt ?? ''),
    model_provider: 'openai',
    model_name: v.model_name,
    temperature: Number(v.temperature),
    max_tokens: v.max_tokens,
    timeout: v.timeout,
    input_schema: JSON.stringify(v.input_schema ?? {}, null, 2),
    output_schema: JSON.stringify(v.output_schema ?? {}, null, 2),
  }
}

/** Exact copy of a stored version as a creation payload (used by "Duplicate"). */
export function versionToConfig(v: AgentVersionRead): AgentVersionConfig {
  return {
    role: v.role,
    system_prompt: v.system_prompt,
    model_provider: 'openai',
    model_name: v.model_name,
    temperature: Number(v.temperature),
    max_tokens: v.max_tokens,
    timeout: v.timeout,
    input_schema: v.input_schema ?? {},
    output_schema: v.output_schema ?? {},
    configuration: asRecord(v.configuration),
    tools: v.tools
      .filter((t) => !!t.tool_key)
      .map((t) => ({
        tool_key: t.tool_key as string,
        permissions: t.permissions.filter((p): p is 'read' | 'write' => p === 'read' || p === 'write'),
        configuration: asRecord(t.configuration),
      })),
    knowledge_bases: buildKnowledgePayload(kbDraftsFromVersion(v)),
  }
}
