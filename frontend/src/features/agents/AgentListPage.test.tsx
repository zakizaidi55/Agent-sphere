import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { AgentListPage } from '@/pages/AgentListPage'

vi.mock('@/app/usePermissions', () => ({
  usePermissions: () => ({ can: () => true, isLoading: false, error: null, workspace: undefined }),
}))

vi.mock('@/features/agents/api', () => ({
  useDeleteAgent: () => ({ mutate: vi.fn(), isPending: false }),
  useDuplicateAgent: () => ({ mutate: vi.fn(), isPending: false }),
  useUpdateAgent: () => ({ mutate: vi.fn(), isPending: false }),
  useAgents: () => ({
    isLoading: false,
    data: [
      {
        id: 'a1',
        tenant_id: 't1',
        name: 'Support Agent',
        description: 'Handles support',
        status: 'published',
        created_by: 'u1',
        published_version_number: 3,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
    ],
  }),
}))

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom')
  return {
    ...actual,
    Link: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  }
})

describe('AgentListPage', () => {
  it('renders agent listing', () => {
    const queryClient = new QueryClient()
    render(
      <QueryClientProvider client={queryClient}>
        <AgentListPage />
      </QueryClientProvider>,
    )

    expect(screen.getByText('Support Agent')).toBeTruthy()
    expect(screen.getByText('published')).toBeTruthy()
  })
})
