/** Minimal toast store (no dependency). `toast.error/success/info` from anywhere; <Toaster/> renders them. */
export type ToastKind = 'success' | 'error' | 'info'
export interface ToastItem {
  id: number
  kind: ToastKind
  message: string
}

let items: ToastItem[] = []
let seq = 0
const listeners = new Set<() => void>()
const emit = () => listeners.forEach((l) => l())
const timers = new Map<number, ReturnType<typeof setTimeout>>()

function push(kind: ToastKind, message: string, ttl = 5000) {
  const id = ++seq
  // identical consecutive messages are collapsed instead of stacking
  items = [...items.filter((t) => !(t.kind === kind && t.message === message)), { id, kind, message }].slice(-4)
  emit()
  if (ttl > 0) timers.set(id, setTimeout(() => dismiss(id), ttl))
  return id
}

export function dismiss(id: number) {
  const t = timers.get(id)
  if (t) clearTimeout(t)
  timers.delete(id)
  items = items.filter((x) => x.id !== id)
  emit()
}

export const toast = {
  success: (m: string) => push('success', m),
  error: (m: string) => push('error', m, 8000),
  info: (m: string) => push('info', m),
  clear: () => {
    timers.forEach((t) => clearTimeout(t))
    timers.clear()
    items = []
    emit()
  },
}

export const subscribeToasts = (cb: () => void) => {
  listeners.add(cb)
  return () => listeners.delete(cb)
}
export const getToasts = () => items
