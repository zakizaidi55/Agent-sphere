import { buildBreadcrumbs } from '@/app/breadcrumbs'
import { NAV, isActive, visibleNav } from '@/app/nav'
import { usePermissions } from '@/app/usePermissions'
import { NotificationBell } from '@/features/approvals/NotificationBell'
import { QuotaBanner } from '@/components/workspace/QuotaBanner'
import { WorkspaceSwitcher } from '@/components/workspace/WorkspaceSwitcher'
import { Skeleton } from '@/components/ui/skeleton'
import { Toaster } from '@/components/ui/toaster'
import { logout } from '@/lib/api-client'
import { useQueryClient } from '@tanstack/react-query'
import { ChevronRight, LogOut, Menu, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'

function SidebarNav({ onNavigate }: { onNavigate?: () => void }) {
  const { can, isLoading } = usePermissions()
  const { pathname, search } = useLocation()
  if (isLoading) {
    return (
      <div className="space-y-2 p-3" aria-label="Loading navigation">
        {Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-7 w-full" />)}
      </div>
    )
  }
  const sections = visibleNav(can)
  return (
    <nav aria-label="Main" className="flex-1 space-y-4 overflow-y-auto p-3">
      {sections.map((s) => (
        <div key={s.title}>
          <p className="px-2 pb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">{s.title}</p>
          <ul className="space-y-0.5">
            {s.items.map((item) => {
              const active = isActive(item, pathname, search)
              const Icon = item.icon
              return (
                <li key={item.to}>
                  <NavLink
                    to={item.to}
                    onClick={onNavigate}
                    aria-current={active ? 'page' : undefined}
                    className={`flex items-center gap-2 rounded-md px-2 py-1.5 text-sm transition-colors ${
                      active ? 'bg-primary/10 font-medium text-foreground' : 'text-muted-foreground hover:bg-muted hover:text-foreground'
                    }`}
                  >
                    <Icon className="h-4 w-4 shrink-0" />
                    {item.label}
                  </NavLink>
                </li>
              )
            })}
          </ul>
        </div>
      ))}
      {sections.length === 0 && <p className="px-2 text-xs text-muted-foreground">No sections are available for your role.</p>}
    </nav>
  )
}

function Breadcrumbs() {
  const { pathname } = useLocation()
  const crumbs = buildBreadcrumbs(pathname)
  return (
    <nav aria-label="Breadcrumb" className="min-w-0 flex-1">
      <ol className="flex items-center gap-1 truncate text-sm">
        {crumbs.map((c, i) => (
          <li key={`${c.label}-${i}`} className="flex items-center gap-1">
            {i > 0 && <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />}
            {c.to ? (
              <Link to={c.to} className="text-muted-foreground hover:text-foreground">{c.label}</Link>
            ) : (
              <span aria-current="page" className="font-medium">{c.label}</span>
            )}
          </li>
        ))}
      </ol>
    </nav>
  )
}

function UserMenu() {
  const { workspace } = usePermissions()
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const navigate = useNavigate()
  const qc = useQueryClient()
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])
  const email = workspace?.user.email ?? 'Account'
  const initials = (workspace?.user.name ?? email).slice(0, 2).toUpperCase()
  return (
    <div className="relative" ref={ref}>
      <button
        aria-label="Account menu"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="flex h-8 w-8 items-center justify-center rounded-full bg-primary text-xs font-semibold text-primary-foreground"
      >
        {initials}
      </button>
      {open && (
        <div role="menu" className="absolute right-0 z-40 mt-2 w-64 rounded-lg border bg-background p-1 shadow-lg">
          <div className="border-b px-3 py-2 text-xs">
            <p className="truncate font-medium">{email}</p>
            {workspace && <p className="text-muted-foreground">{workspace.name} · {workspace.role}</p>}
          </div>
          <Link role="menuitem" to="/settings" onClick={() => setOpen(false)} className="block rounded px-3 py-2 text-sm hover:bg-muted">Workspace settings</Link>
          <Link role="menuitem" to="/usage" onClick={() => setOpen(false)} className="block rounded px-3 py-2 text-sm hover:bg-muted">Usage & billing</Link>
          <button
            role="menuitem"
            className="flex w-full items-center gap-2 rounded px-3 py-2 text-left text-sm hover:bg-muted"
            onClick={async () => {
              setOpen(false)
              await logout()
              qc.clear()
              navigate('/login', { replace: true })
            }}
          >
            <LogOut className="h-4 w-4" /> Sign out
          </button>
        </div>
      )}
    </div>
  )
}

/** Routes that need the whole viewport (the React Flow canvas). */
const FULL_BLEED = /^\/workflows\/[^/]+$/

export function AppShell() {
  const [mobileOpen, setMobileOpen] = useState(false)
  const { pathname } = useLocation()
  const { workspace, error } = usePermissions()
  useEffect(() => setMobileOpen(false), [pathname])
  const fullBleed = FULL_BLEED.test(pathname)

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-background text-foreground">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-[80] focus:rounded focus:bg-background focus:px-3 focus:py-2">
        Skip to content
      </a>
      <aside className="hidden w-60 shrink-0 flex-col border-r bg-muted/20 md:flex" aria-label="Sidebar">
        <div className="flex h-14 items-center border-b px-4 font-semibold">AgentSphere</div>
        <SidebarNav />
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 md:hidden" role="dialog" aria-modal="true" aria-label="Navigation menu">
          <div className="absolute inset-0 bg-black/50" onClick={() => setMobileOpen(false)} />
          <aside className="relative flex h-full w-72 max-w-[85vw] flex-col bg-background shadow-xl">
            <div className="flex h-14 items-center justify-between border-b px-4 font-semibold">
              AgentSphere
              <button aria-label="Close menu" onClick={() => setMobileOpen(false)}><X className="h-5 w-5" /></button>
            </div>
            <div className="border-b p-3"><WorkspaceSwitcher /></div>
            <SidebarNav onNavigate={() => setMobileOpen(false)} />
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-3 border-b px-3 md:px-6">
          <button aria-label="Open menu" className="md:hidden" onClick={() => setMobileOpen(true)}>
            <Menu className="h-5 w-5" />
          </button>
          <Breadcrumbs />
          <div className="hidden sm:block"><WorkspaceSwitcher /></div>
          <NotificationBell />
          <UserMenu />
        </header>
        {workspace && workspace.status !== 'active' && (
          <div role="alert" className="border-b border-amber-500/50 bg-amber-100 px-4 py-2 text-sm text-amber-950">
            This workspace is <strong>{workspace.status}</strong>. New work is rejected.{' '}
            <Link className="underline" to="/settings">Workspace settings</Link>
          </div>
        )}
        {error && !workspace && (
          <div role="alert" className="border-b border-destructive/40 bg-red-50 px-4 py-2 text-sm text-red-950">
            Could not load workspace details ({(error as Error).message}). Navigation is limited.
          </div>
        )}
        <QuotaBanner />
        <main id="main" tabIndex={-1} className={fullBleed ? 'min-h-0 flex-1 overflow-hidden' : 'min-h-0 flex-1 overflow-y-auto'}>
          <Outlet />
        </main>
      </div>
      <Toaster />
    </div>
  )
}

export { NAV }
