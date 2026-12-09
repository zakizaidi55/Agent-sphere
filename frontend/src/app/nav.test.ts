import { describe, expect, it } from 'vitest'
import { buildBreadcrumbs } from './breadcrumbs'
import { NAV, isActive, visibleNav } from './nav'

const OWNER = new Set(NAV.flatMap((s) => s.items.map((i) => i.permission)))
const can = (set: Set<string>) => (p: string) => set.has(p)

describe('navigation structure', () => {
  it('has exactly the specified sections and entries, in order', () => {
    expect(NAV.map((s) => s.title)).toEqual(['Overview', 'AI Workforce', 'Automation', 'Knowledge & Tools', 'Workspace'])
    expect(NAV.flatMap((s) => s.items.map((i) => i.label))).toEqual([
      'Dashboard', 'Agents', 'Workflows', 'Workflow Builder', 'Executions', 'Triggers & Schedules', 'Approvals',
      'Knowledge Bases', 'Integrations', 'Tool Registry', 'Team Members', 'Usage & Billing', 'Audit Logs', 'Settings',
    ])
  })

  it('shows everything to a role that holds every permission', () => {
    expect(visibleNav(can(OWNER)).flatMap((s) => s.items).length).toBe(14)
  })

  it('hides entries the role cannot use and drops empty sections', () => {
    const viewer = new Set(['workspace:read', 'agent:read', 'workflow:read', 'knowledge:read', 'tool:read', 'trigger:read'])
    const labels = visibleNav(can(viewer)).flatMap((s) => s.items.map((i) => i.label))
    expect(labels).toContain('Agents')
    expect(labels).not.toContain('Audit Logs')
    expect(labels).not.toContain('Usage & Billing')
    expect(labels).not.toContain('Approvals')
    expect(labels).not.toContain('Workflow Builder')      // needs workflow:create
    expect(visibleNav(can(new Set())).length).toBe(0)
  })

  it('highlights the active entry, including nested and aliased routes', () => {
    const find = (l: string) => NAV.flatMap((s) => s.items).find((i) => i.label === l)!
    expect(isActive(find('Agents'), '/agents/123/edit')).toBe(true)
    expect(isActive(find('Agents'), '/workflows')).toBe(false)
    expect(isActive(find('Usage & Billing'), '/plans')).toBe(true)
    expect(isActive(find('Workflows'), '/workflows', '?create=1')).toBe(false)
    expect(isActive(find('Workflow Builder'), '/workflows', '?create=1')).toBe(true)
    expect(isActive(find('Executions'), '/executions/abc')).toBe(true)
  })
})

describe('breadcrumbs', () => {
  it('maps routes to readable trails', () => {
    expect(buildBreadcrumbs('/dashboard')).toEqual([{ label: 'Dashboard' }])
    expect(buildBreadcrumbs('/agents')).toEqual([{ label: 'Agents' }])
    expect(buildBreadcrumbs('/agents/new')).toEqual([{ label: 'Agents', to: '/agents' }, { label: 'New' }])
    expect(buildBreadcrumbs('/executions/0a1b2c3d-1111-2222-3333-444455556666')).toEqual([
      { label: 'Executions', to: '/executions' }, { label: 'Details' }])
    expect(buildBreadcrumbs('/agents/0a1b2c3d-1111-2222-3333-444455556666/edit')).toEqual([
      { label: 'Agents', to: '/agents' }, { label: 'Details', to: '/agents/0a1b2c3d-1111-2222-3333-444455556666' }, { label: 'Edit' }])
    expect(buildBreadcrumbs('/plans')).toEqual([{ label: 'Usage & Billing', to: '/usage' }, { label: 'Plans' }])
    expect(buildBreadcrumbs('/audit-logs')[0].label).toBe('Audit Logs')
    expect(buildBreadcrumbs('/')).toEqual([{ label: 'Dashboard' }])
  })
})
