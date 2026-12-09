import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { AgentToolsEditor } from '@/features/tools/AgentToolsEditor'
import { buildToolPayload } from '@/features/tools/helpers'
import type { AgentToolDraft, ToolRead } from '@/types/tools'

const tools = [
  {
    key: 'slack.post_message', name: 'Send Slack message', description: 'Post', category: 'slack',
    version: '1.0.0', provider: 'slack', risk: 'write',
    settingsSchema: { properties: { allowedChannels: { type: 'array' } } },
  },
] as unknown as ToolRead[]

vi.mock('@/features/tools/api', () => ({
  useToolCatalog: () => ({ data: { tools, categories: ['slack'] }, isLoading: false, error: null }),
  useConnections: () => ({
    data: [
      { id: 'c-slack', provider: 'slack', name: 'Team Slack', status: 'active', scope: 'tenant' },
      { id: 'c-old', provider: 'slack', name: 'Old Slack', status: 'revoked', scope: 'tenant' },
    ],
  }),
}))

function Harness({ onDrafts }: { onDrafts: (d: AgentToolDraft[]) => void }) {
  const [value, setValue] = useState<AgentToolDraft[]>([])
  onDrafts(value)
  return (
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <AgentToolsEditor value={value} onChange={setValue} />
      </MemoryRouter>
    </QueryClientProvider>
  )
}

describe('AgentToolsEditor', () => {
  it('enables a tool, offers only active connections, and defaults to read-only', () => {
    let drafts: AgentToolDraft[] = []
    render(<Harness onDrafts={(d) => (drafts = d)} />)
    expect(screen.queryByLabelText('Connection')).toBeNull()
    fireEvent.click(screen.getByLabelText('Enable Send Slack message'))
    const select = screen.getByLabelText('Connection') as HTMLSelectElement
    expect(Array.from(select.options).map((o) => o.text)).toEqual([
      'Select a slack connection…',
      'Team Slack',
    ])
    expect((screen.getByLabelText('Access') as HTMLSelectElement).value).toBe('read_only')
    expect(screen.getByText(/blocked until write access is granted/)).toBeTruthy()
    expect(drafts[0].toolKey).toBe('slack.post_message')
  })

  it('produces the configured payload', () => {
    let drafts: AgentToolDraft[] = []
    render(<Harness onDrafts={(d) => (drafts = d)} />)
    fireEvent.click(screen.getByLabelText('Enable Send Slack message'))
    fireEvent.change(screen.getByLabelText('Connection'), { target: { value: 'c-slack' } })
    fireEvent.change(screen.getByLabelText('Access'), { target: { value: 'read_write' } })
    fireEvent.change(screen.getByLabelText(/Allowed Slack channel IDs/), { target: { value: 'C0123456789' } })
    fireEvent.change(screen.getByLabelText('Human approval'), { target: { value: 'always' } })
    expect(buildToolPayload(drafts, tools)).toEqual([
      {
        tool_key: 'slack.post_message',
        permissions: ['read', 'write'],
        configuration: {
          connectionId: 'c-slack',
          settings: { allowedChannels: ['C0123456789'] },
          approval: { mode: 'always' },
        },
      },
    ])
  })

  it('can disable a tool again', () => {
    let drafts: AgentToolDraft[] = []
    render(<Harness onDrafts={(d) => (drafts = d)} />)
    const box = screen.getByLabelText('Enable Send Slack message')
    fireEvent.click(box)
    fireEvent.click(box)
    expect(drafts).toEqual([])
  })
})
