export interface Crumb {
  label: string
  to?: string
}

const TOP: Record<string, string> = {
  dashboard: 'Dashboard', agents: 'Agents', workflows: 'Workflows', executions: 'Executions', automation: 'Triggers & Schedules',
  approvals: 'Approvals', knowledge: 'Knowledge Bases', integrations: 'Integrations', tools: 'Tool Registry', team: 'Team Members',
  usage: 'Usage & Billing', plans: 'Plans', 'audit-logs': 'Audit Logs', settings: 'Settings', onboarding: 'Create workspace',
}
const SUB: Record<string, string> = { new: 'New', edit: 'Edit', oauth: 'OAuth', callback: 'Callback' }
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-/i

/** pathname -> breadcrumb trail. Ids render as "Details" (pages show their own titles). */
export function buildBreadcrumbs(pathname: string): Crumb[] {
  const parts = pathname.split('/').filter(Boolean)
  if (parts.length === 0) return [{ label: 'Dashboard' }]
  const crumbs: Crumb[] = []
  let acc = ''
  parts.forEach((part, i) => {
    acc += `/${part}`
    const last = i === parts.length - 1
    let label = i === 0 ? TOP[part] : SUB[part]
    if (!label) label = UUID.test(part) || i > 0 ? (SUB[part] ?? 'Details') : part
    if (i === 0 && !TOP[part]) label = part.charAt(0).toUpperCase() + part.slice(1)
    crumbs.push({ label, to: last ? undefined : acc })
  })
  if (parts[0] === 'plans') return [{ label: 'Usage & Billing', to: '/usage' }, { label: 'Plans' }]
  return crumbs
}
