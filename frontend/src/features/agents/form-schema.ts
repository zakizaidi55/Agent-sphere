import { z } from 'zod'

export const agentFormSchema = z.object({
  name: z.string().min(1, 'Name is required').max(255),
  description: z.string().max(5000).optional().default(''),
  role: z.string().max(128).optional().default('assistant'),
  system_prompt: z.string().max(12000).default(''),
  user_prompt: z.string().min(1, 'User prompt is required').max(12000),
  model_provider: z.literal('openai'),
  model_name: z.string().min(1).max(128),
  temperature: z.number().min(0).max(2),
  max_tokens: z.number().int().min(1).max(8192),
  timeout: z.number().int().min(1).max(300),
  input_schema: z.string().default('{}'),
  output_schema: z.string().default('{}'),
})

export type AgentFormValues = z.infer<typeof agentFormSchema>
export type AgentFormInput = z.input<typeof agentFormSchema>

export const agentFormDefaults: AgentFormValues = {
  name: '',
  description: '',
  role: 'assistant',
  system_prompt: '',
  user_prompt: 'Answer based on input: {input}',
  model_provider: 'openai',
  model_name: 'llama3.2:1b',
  temperature: 0.2,
  max_tokens: 1024,
  timeout: 30,
  input_schema: '{}',
  output_schema: '{}',
}
