import { Button } from '@/components/ui/button'
import { useMarkNotificationsRead, useNotifications } from '@/features/approvals/api'
import { fmtDate } from '@/features/approvals/helpers'
import { Bell } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'

/** In-app notifications (real data from /notifications). */
export function NotificationBell() {
  const [open, setOpen] = useState(false)
  const navigate = useNavigate()
  const { data } = useNotifications()
  const { mutate: markRead } = useMarkNotificationsRead()
  const unread = data?.unread ?? 0

  return (
    <div className="relative">
      <Button
        variant="outline"
        size="sm"
        aria-label={`Notifications${unread ? ` (${unread} unread)` : ''}`}
        onClick={() => setOpen((o) => !o)}
      >
        <Bell className="h-4 w-4" />
        {unread > 0 && (
          <span
            data-testid="unread-count"
            className="ml-1 rounded-full bg-destructive px-1.5 text-[10px] font-semibold text-destructive-foreground"
          >
            {unread}
          </span>
        )}
      </Button>
      {open && (
        <div className="absolute right-0 z-30 mt-2 w-80 rounded-lg border bg-background p-2 shadow-lg">
          <div className="mb-1 flex items-center justify-between px-1 text-xs">
            <span className="font-medium">Notifications</span>
            {unread > 0 && (
              <button className="text-muted-foreground underline" onClick={() => markRead(undefined)}>
                Mark all read
              </button>
            )}
          </div>
          {data?.items.length === 0 && (
            <p className="p-3 text-center text-xs text-muted-foreground">Nothing yet.</p>
          )}
          <ul className="max-h-80 overflow-y-auto">
            {data?.items.map((n) => (
              <li key={n.id}>
                <button
                  className={`w-full rounded-md p-2 text-left text-xs hover:bg-muted ${n.readAt ? 'opacity-60' : ''}`}
                  onClick={() => {
                    markRead(n.id)
                    setOpen(false)
                    if (n.link) navigate(n.link)
                  }}
                >
                  <div className="font-medium">{n.title}</div>
                  {n.body && <div className="line-clamp-2 text-muted-foreground">{n.body}</div>}
                  <div className="text-[10px] text-muted-foreground">{fmtDate(n.createdAt)}</div>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
