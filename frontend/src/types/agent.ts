export type AgentStatus = 'draft' | 'published' | 'archived'
export type AgentExecutionStatus = 'pending' | 'running' | 'completed' | 'failed'

export interface AgentRead {
  id: string
  tenant_id: string
  name: string
  description: string | null
  status: AgentStatus
  created_by: string | null
  published_version_number: number | null
  created_at: string
  updated_at: string
}

export interface AgentToolConfig {
  tool_key: string
  permissions: string[]
  configuration: Record<string, unknown>
}

export interface AgentKnowledgeBaseConfig {
  knowledge_base_id: string
  retrieval_configuration: Record<string, unknown>
}

export interface AgentVersionConfig {
  role?: string | null
  system_prompt: string
  model_provider: 'openai'
  model_name: string
  temperature: number
  max_tokens: number
  timeout: number
  input_schema: Record<string, unknown>
  output_schema: Record<string, unknown>
  configuration: Record<string, unknown>
  tools: AgentToolConfig[]
  knowledge_bases: AgentKnowledgeBaseConfig[]
}

export interface AgentVersionRead {
  id: string
  agent_id: string
  tenant_id: string
  version_number: number
  status: AgentStatus
  role: string | null
  system_prompt: string
  model_provider: string
  model_name: string
  temperature: number
  max_tokens: number
  timeout: number
  input_schema: Record<string, unknown>
  output_schema: Record<string, unknown>
  configuration: Record<string, unknown>
  created_by: string | null
  created_at: string
  published_at: string | null
  tools: Array<{
    id: string
    tool_key: string | null
    permissions: string[]
    configuration: Record<string, unknown>
  }>
  knowledge_bases: Array<{
    id: string
    knowledge_base_id: string
    retrieval_configuration: Record<string, unknown>
  }>
}

export interface AgentExecutionRead {
  id: string
  agent_id: string
  agent_version_id: string
  execution_id: string | null
  status: AgentExecutionStatus
  input_payload: Record<string, unknown>
  output_payload: Record<string, unknown> | null
  error_message: string | null
  token_usage: Record<string, unknown>
  duration_ms: number | null
  created_at: string
}

export interface AgentDetail {
  agent: AgentRead
  draft: AgentVersionRead
}

export interface AgentCreatePayload {
  name: string
  description?: string
  version: AgentVersionConfig
}

export interface AgentTestPayload {
  input: Record<string, unknown>
  version_number?: number
}
