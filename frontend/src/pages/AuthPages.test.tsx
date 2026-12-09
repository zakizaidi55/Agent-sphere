import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { LoginPage, OnboardingPage, RegisterPage, safeNext } from '@/pages/AuthPages'
import { apiClient } from '@/lib/api-client'

const login = vi.fn()
const register = vi.fn()
vi.mock('@/lib/api-client', () => ({
  apiClient: { post: vi.fn() },
  loginWithPassword: (...a: unknown[]) => login(...a),
  registerAccount: (...a: unknown[]) => register(...a),
  clearSession: vi.fn(),
  ensureDevSession: vi.fn(),
  setActiveTenantId: vi.fn(),
}))

function Where() {
  const l = useLocation()
  return <div data-testid="where">{l.pathname}</div>
}
const app = (initial: string) => (
  <MemoryRouter initialEntries={[initial]}>
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />
      <Route path="/onboarding" element={<OnboardingPage />} />
      <Route path="*" element={<Where />} />
    </Routes>
  </MemoryRouter>
)
beforeEach(() => { login.mockReset(); register.mockReset(); vi.mocked(apiClient.post).mockReset() })

describe('safeNext (no open redirects)', () => {
  it('only accepts same-app paths', () => {
    expect(safeNext('/agents?x=1')).toBe('/agents?x=1')
    expect(safeNext('//evil.example')).toBe('/dashboard')
    expect(safeNext('https://evil.example')).toBe('/dashboard')
    expect(safeNext(null)).toBe('/dashboard')
  })
})

describe('LoginPage', () => {
  it('validates before calling the API', async () => {
    render(app('/login'))
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Email is required')).toBeTruthy()
    expect(screen.getByText('Password is required')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'nope' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Enter a valid email')).toBeTruthy()
    expect(login).not.toHaveBeenCalled()
  })

  it('signs in and goes to the remembered page', async () => {
    login.mockResolvedValue(undefined)
    render(app('/login?next=%2Fknowledge%2Fabc'))
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.co' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret-pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(login).toHaveBeenCalledWith('a@b.co', 'secret-pw'))
    expect((await screen.findByTestId('where')).textContent).toBe('/knowledge/abc')
  })

  it('shows a clear message for bad credentials and rate limiting', async () => {
    login.mockRejectedValueOnce({ response: { status: 401, data: { detail: 'Invalid credentials' } } })
    render(app('/login'))
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.co' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'wrong' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect((await screen.findByRole('alert')).textContent).toBe('Invalid credentials')
    login.mockRejectedValueOnce({ response: { status: 429, data: { detail: 'x' } } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('Too many attempts'))
  })
})

describe('RegisterPage', () => {
  it('checks the password rules and confirmation', async () => {
    render(app('/register'))
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.co' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'short' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByText('At least 8 characters')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'long-enough-1' } })
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'different-1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByText('Passwords do not match')).toBeTruthy()
    expect(register).not.toHaveBeenCalled()
  })

  it('registers, signs in and continues to workspace onboarding; shows server errors', async () => {
    register.mockRejectedValueOnce({ response: { data: { detail: 'Email already registered' } } })
    render(app('/register'))
    const fill = () => {
      fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.co' } })
      fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'long-enough-1' } })
      fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'long-enough-1' } })
      fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    }
    fill()
    expect((await screen.findByRole('alert')).textContent).toBe('Email already registered')
    register.mockResolvedValue(undefined)
    login.mockResolvedValue(undefined)
    fill()
    await waitFor(() => expect(login).toHaveBeenCalledWith('a@b.co', 'long-enough-1'))
    expect((await screen.findByLabelText('Workspace name'))).toBeTruthy()
  })
})

describe('OnboardingPage', () => {
  it('derives an identifier from the name and creates the workspace', async () => {
    vi.mocked(apiClient.post).mockResolvedValue({ data: { id: 'w1' } })
    render(app('/onboarding'))
    fireEvent.change(screen.getByLabelText('Workspace name'), { target: { value: 'Acme Robotics Ltd.' } })
    expect((screen.getByLabelText('Identifier') as HTMLInputElement).value).toBe('acme-robotics-ltd')
    fireEvent.click(screen.getByRole('button', { name: 'Create workspace' }))
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith('/organizations', { name: 'Acme Robotics Ltd.', slug: 'acme-robotics-ltd' }))
    expect((await screen.findByTestId('where')).textContent).toBe('/dashboard')
  })

  it('reports a taken identifier', async () => {
    vi.mocked(apiClient.post).mockRejectedValue(new Error('An organization with this slug already exists'))
    render(app('/onboarding'))
    fireEvent.change(screen.getByLabelText('Workspace name'), { target: { value: 'Taken' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create workspace' }))
    expect((await screen.findByRole('alert')).textContent).toContain('already exists')
  })
})
