import { QueryClientProvider, useMutation } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Toaster } from '@/components/ui/toaster'
import { createQueryClient } from '@/lib/query-client'
import { toast } from '@/lib/toast'

afterEach(() => { toast.clear(); vi.useRealTimers() })

describe('toast system', () => {
  it('shows, dismisses and collapses duplicate toasts', () => {
    render(<Toaster />)
    act(() => { toast.success('Saved'); toast.success('Saved'); toast.error('Boom') })
    expect(screen.getAllByTestId('toast-success')).toHaveLength(1)
    expect(screen.getByRole('alert').textContent).toContain('Boom')
    fireEvent.click(screen.getAllByLabelText('Dismiss notification')[0])
    expect(screen.queryByTestId('toast-success')).toBeNull()
  })

  it('auto-dismisses', () => {
    vi.useFakeTimers()
    render(<Toaster />)
    act(() => { toast.info('Hello') })
    expect(screen.getByText('Hello')).toBeTruthy()
    act(() => { vi.advanceTimersByTime(5100) })
    expect(screen.queryByText('Hello')).toBeNull()
  })
})

function Trigger({ fn, meta }: { fn: () => Promise<unknown>; meta?: { success?: string; silent?: boolean } }) {
  const m = useMutation({ mutationFn: fn, meta })
  return <button onClick={() => m.mutate()}>go</button>
}
const wrap = (ui: React.ReactNode) => render(<QueryClientProvider client={createQueryClient()}>{ui}<Toaster /></QueryClientProvider>)

describe('query client mutation policy', () => {
  it('toasts failures and declared successes', async () => {
    wrap(<><Trigger fn={() => Promise.reject(new Error('Nope'))} /><Trigger fn={() => Promise.resolve(1)} meta={{ success: 'Agent created' }} /></>)
    fireEvent.click(screen.getAllByText('go')[0])
    expect((await screen.findByTestId('toast-error')).textContent).toContain('Nope')
    fireEvent.click(screen.getAllByText('go')[1])
    expect((await screen.findByTestId('toast-success')).textContent).toContain('Agent created')
  })

  it('does not toast quota rejections (the banner handles them) or silent mutations', async () => {
    const quota = Object.assign(new Error('Limit'), { quota: { code: 'quota_exceeded' } })
    wrap(<><Trigger fn={() => Promise.reject(quota)} /><Trigger fn={() => Promise.reject(new Error('quiet'))} meta={{ silent: true }} /></>)
    fireEvent.click(screen.getAllByText('go')[0])
    fireEvent.click(screen.getAllByText('go')[1])
    await new Promise((r) => setTimeout(r, 50))
    await waitFor(() => expect(screen.queryByTestId('toast-error')).toBeNull())
  })

  it('does not retry client errors', async () => {
    const qc = createQueryClient()
    const retry = qc.getDefaultOptions().queries!.retry as (n: number, e: unknown) => boolean
    expect(retry(0, Object.assign(new Error('x'), { status: 404 }))).toBe(false)
    expect(retry(0, Object.assign(new Error('x'), { status: 503 }))).toBe(true)
    expect(retry(1, Object.assign(new Error('x'), { status: 503 }))).toBe(false)
    expect(retry(0, new Error('network'))).toBe(true)
  })
})
