import { dismiss, getToasts, subscribeToasts } from '@/lib/toast'
import { X } from 'lucide-react'
import { useSyncExternalStore } from 'react'

const tone = {
  success: 'border-green-600/40 bg-green-50 text-green-950',
  error: 'border-destructive/40 bg-red-50 text-red-950',
  info: 'border-border bg-background text-foreground',
} as const

export function Toaster() {
  const toasts = useSyncExternalStore(subscribeToasts, getToasts)
  return (
    <div aria-live="polite" className="pointer-events-none fixed bottom-4 right-4 z-[70] flex w-80 max-w-[calc(100vw-2rem)] flex-col gap-2">
      {toasts.map((t) => (
        <div
          key={t.id}
          role={t.kind === 'error' ? 'alert' : 'status'}
          data-testid={`toast-${t.kind}`}
          className={`pointer-events-auto flex items-start gap-2 rounded-md border p-3 text-sm shadow-md ${tone[t.kind]}`}
        >
          <p className="flex-1">{t.message}</p>
          <button aria-label="Dismiss notification" className="opacity-60 hover:opacity-100" onClick={() => dismiss(t.id)}>
            <X className="h-4 w-4" />
          </button>
        </div>
      ))}
    </div>
  )
}
