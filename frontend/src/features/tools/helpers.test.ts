import { describe, expect, it } from 'vitest'
import type { AgentToolDraft, ToolRead } from '@/types/tools'
import {
  buildCredentials,
  buildToolPayload,
  fieldLabel,
  formatList,
  listSettingKeys,
  newToolDraft,
  parseList,
  statusTone,
} from './helpers'

const slack = {
  key: 'slack.post_message',
  provider: 'slack',
  risk: 'write',
  settingsSchema: {
    properties: {
      allowedChannels: { type: 'array' },
      allowBroadcastMentions: { type: 'boolean' },
    },
  },
} as unknown as ToolRead

describe('tool helpers', () => {
  it('parses and formats comma/newline lists', () => {
    expect(parseList(' a, b\nc ,, ')).toEqual(['a', 'b', 'c'])
    expect(formatList(['x', 'y'])).toBe('x, y')
    expect(formatList(undefined)).toBe('')
  })

  it('finds list-valued settings from the tool schema', () => {
    expect(listSettingKeys(slack)).toEqual(['allowedChannels'])
  })

  it('builds the agent tools payload with access, connection, settings, approval, limits', () => {
    const draft: AgentToolDraft = {
      ...newToolDraft(slack),
      access: 'read_write',
      connectionId: 'conn-1',
      settings: { allowedChannels: 'C0123456789, C0000000001', allowBroadcastMentions: '' },
      approvalMode: 'always',
      approverRoles: 'owner',
      maxCalls: '3',
      timeoutSeconds: '10',
    }
    expect(buildToolPayload([draft], [slack])).toEqual([
      {
        tool_key: 'slack.post_message',
        permissions: ['read', 'write'],
        configuration: {
          connectionId: 'conn-1',
          settings: { allowedChannels: ['C0123456789', 'C0000000001'] },
          approval: { mode: 'always', approverRoles: ['owner'] },
          limits: { maxCalls: 3, timeoutSeconds: 10 },
        },
      },
    ])
  })

  it('defaults to read-only with an empty configuration', () => {
    expect(buildToolPayload([newToolDraft(slack)], [slack])).toEqual([
      { tool_key: 'slack.post_message', permissions: ['read'], configuration: {} },
    ])
  })

  it('drops empty credential fields and labels fields', () => {
    expect(buildCredentials({ token: ' abc ', username: '  ', port: '587' })).toEqual({
      token: ' abc ',
      port: '587',
    })
    expect(fieldLabel('api_key')).toBe('API key')
    expect(fieldLabel('header_name')).toBe('Header name')
  })

  it('maps statuses to tones', () => {
    expect(statusTone('succeeded')).toBe('success')
    expect(statusTone('timeout')).toBe('destructive')
    expect(statusTone('awaiting_approval')).toBe('warning')
    expect(statusTone('denied')).toBe('secondary')
  })
})
