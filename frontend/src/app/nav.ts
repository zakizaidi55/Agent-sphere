import {
  BarChart3,
  BookOpen,
  Bot,
  CalendarClock,
  ClipboardCheck,
  FileClock,
  GitBranch,
  LayoutDashboard,
  Library,
  PlayCircle,
  Plug,
  Settings,
  Users,
  Wrench,
  type LucideIcon,
} from 'lucide-react'

export interface NavItem {
  label: string
  to: string
  icon: LucideIcon
  /** Permission needed to *see* the entry (the backend still enforces access). */
  permission: string
  /** Additional path prefixes that keep this entry highlighted. */
  match?: string[]
}
export interface NavSection {
  title: string
  items: NavItem[]
}

export const NAV: NavSection[] = [
  { title: 'Overview', items: [{ label: 'Dashboard', to: '/dashboard', icon: LayoutDashboard, permission: 'workspace:read' }] },
  {
    title: 'AI Workforce',
    items: [
      { label: 'Agents', to: '/agents', icon: Bot, permission: 'agent:read' },
      { label: 'Workflows', to: '/workflows', icon: GitBranch, permission: 'workflow:read' },
      { label: 'Workflow Builder', to: '/workflows?create=1', icon: Wrench, permission: 'workflow:create', match: [] },
      { label: 'Executions', to: '/executions', icon: PlayCircle, permission: 'workflow:read' },
    ],
  },
  {
    title: 'Automation',
    items: [
      { label: 'Triggers & Schedules', to: '/automation', icon: CalendarClock, permission: 'trigger:read' },
      { label: 'Approvals', to: '/approvals', icon: ClipboardCheck, permission: 'approval:read' },
    ],
  },
  {
    title: 'Knowledge & Tools',
    items: [
      { label: 'Knowledge Bases', to: '/knowledge', icon: BookOpen, permission: 'knowledge:read' },
      { label: 'Integrations', to: '/integrations', icon: Plug, permission: 'integration:read' },
      { label: 'Tool Registry', to: '/tools', icon: Library, permission: 'tool:read' },
    ],
  },
  {
    title: 'Workspace',
    items: [
      { label: 'Team Members', to: '/team', icon: Users, permission: 'workspace:read' },
      { label: 'Usage & Billing', to: '/usage', icon: BarChart3, permission: 'usage:read', match: ['/plans'] },
      { label: 'Audit Logs', to: '/audit-logs', icon: FileClock, permission: 'audit:read' },
      { label: 'Settings', to: '/settings', icon: Settings, permission: 'workspace:read' },
    ],
  },
]

export function visibleNav(can: (p: string) => boolean): NavSection[] {
  return NAV.map((s) => ({ ...s, items: s.items.filter((i) => can(i.permission)) })).filter((s) => s.items.length > 0)
}

export function isActive(item: NavItem, pathname: string, search = ''): boolean {
  const base = item.to.split('?')[0]
  if (item.to.includes('?create=1')) return pathname === '/workflows' && search.includes('create=1')
  if (base === '/workflows' && search.includes('create=1')) return false
  const prefixes = [base, ...(item.match ?? [])]
  return prefixes.some((p) => pathname === p || pathname.startsWith(p + '/'))
}
