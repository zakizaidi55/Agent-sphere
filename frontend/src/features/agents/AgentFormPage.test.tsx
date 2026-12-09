import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { AgentFormPage } from '@/pages/AgentFormPage'

const createAgentMock = vi.fn()
const navigateMock = vi.fn()

vi.mock('@/features/agents/api', () => ({
  useCreateAgent: () => ({
    mutate: createAgentMock,
    isPending: false,
    error: null,
  }),
}))

vi.mock('@/features/tools/api', () => ({
  useToolCatalog: () => ({ data: { tools: [], categories: [] }, isLoading: false, error: null }),
  useConnections: () => ({ data: [] }),
  apiErrorMessage: (e: Error) => e.message,
}))

vi.mock('@/features/knowledge/api', () => ({
  useKnowledgeBases: () => ({ data: [], isLoading: false, error: null }),
}))

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom')
  return {
    ...actual,
    useNavigate: () => navigateMock,
  }
})

describe('AgentFormPage', () => {
  it('submits create agent payload', async () => {
    const queryClient = new QueryClient()
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <AgentFormPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )

    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'My Agent' },
    })
    fireEvent.change(screen.getByLabelText('User prompt template'), {
      target: { value: 'Answer: {input[question]}' },
    })

    fireEvent.click(screen.getByRole('button', { name: 'Create Agent' }))

    await waitFor(() => expect(createAgentMock).toHaveBeenCalledTimes(1))
    const payload = createAgentMock.mock.calls[0][0]
    expect(payload.name).toBe('My Agent')
    expect(payload.version.configuration.user_prompt).toBe('Answer: {input[question]}')
  })
})
