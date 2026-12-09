import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { apiClient, clearSession, ensureDevSession, loginWithPassword, registerAccount, setActiveTenantId } from '@/lib/api-client'
import { zodResolver } from '@hookform/resolvers/zod'
import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { z } from 'zod'

function Shell({ title, subtitle, children }: { title: string; subtitle: string; children: React.ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-muted/30 p-4">
      <div className="w-full max-w-sm space-y-5 rounded-lg border bg-background p-6 shadow-sm">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">AgentSphere</p>
          <h1 className="text-xl font-semibold">{title}</h1>
          <p className="text-sm text-muted-foreground">{subtitle}</p>
        </div>
        {children}
      </div>
    </div>
  )
}

const loginSchema = z.object({
  email: z.string().min(1, 'Email is required').email('Enter a valid email'),
  password: z.string().min(1, 'Password is required'),
})
type LoginValues = z.infer<typeof loginSchema>

/** Only same-app relative paths are honoured (no open redirects). */
export function safeNext(next: string | null): string {
  return next && next.startsWith('/') && !next.startsWith('//') ? next : '/dashboard'
}

export function LoginPage() {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<LoginValues>({ resolver: zodResolver(loginSchema), defaultValues: { email: '', password: '' } })

  const onSubmit = async (v: LoginValues) => {
    setError(null)
    try {
      await loginWithPassword(v.email, v.password)
      navigate(safeNext(params.get('next')), { replace: true })
    } catch (e) {
      const r = (e as { response?: { status?: number; data?: { detail?: unknown } } }).response
      setError(
        r?.status === 429
          ? 'Too many attempts. Please wait a moment and try again.'
          : typeof r?.data?.detail === 'string'
            ? r.data.detail
            : 'Sign-in failed. Check your email and password.',
      )
    }
  }

  return (
    <Shell title="Sign in" subtitle="Welcome back to your AI workforce.">
      <form className="space-y-3" onSubmit={form.handleSubmit(onSubmit)} noValidate>
        <div className="space-y-1.5">
          <Label htmlFor="login-email">Email</Label>
          <Input id="login-email" type="email" autoComplete="email" {...form.register('email')} />
          {form.formState.errors.email && <p className="text-xs text-destructive">{form.formState.errors.email.message}</p>}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="login-password">Password</Label>
          <Input id="login-password" type="password" autoComplete="current-password" {...form.register('password')} />
          {form.formState.errors.password && <p className="text-xs text-destructive">{form.formState.errors.password.message}</p>}
        </div>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <Button type="submit" className="w-full" disabled={form.formState.isSubmitting}>
          {form.formState.isSubmitting && <Loader2 className="h-4 w-4 animate-spin" />}
          Sign in
        </Button>
      </form>
      <p className="text-center text-sm">
        New here? <Link className="underline" to="/register">Create an account</Link>
      </p>
      {import.meta.env.DEV && (
        <Button
          variant="outline"
          className="w-full"
          onClick={async () => {
            localStorage.removeItem('agentsphere_no_dev_session')
            clearSession({ disableDev: false })
            await ensureDevSession(true)
            navigate('/dashboard', { replace: true })
          }}
        >
          Use local development session
        </Button>
      )}
    </Shell>
  )
}

const registerSchema = z
  .object({
    firstName: z.string().max(128).optional(),
    email: z.string().min(1, 'Email is required').email('Enter a valid email'),
    password: z.string().min(8, 'At least 8 characters'),
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, { path: ['confirm'], message: 'Passwords do not match' })
type RegisterValues = z.infer<typeof registerSchema>

export function RegisterPage() {
  const navigate = useNavigate()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<RegisterValues>({
    resolver: zodResolver(registerSchema),
    defaultValues: { firstName: '', email: '', password: '', confirm: '' },
  })

  const onSubmit = async (v: RegisterValues) => {
    setError(null)
    try {
      await registerAccount(v.email, v.password, v.firstName || undefined)
      await loginWithPassword(v.email, v.password)
      navigate('/onboarding', { replace: true })
    } catch (e) {
      const d = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
      setError(
        typeof d === 'string'
          ? d
          : Array.isArray(d)
            ? d.map((x: { msg?: string }) => x.msg).join('; ')
            : 'Could not create the account.',
      )
    }
  }

  return (
    <Shell title="Create your account" subtitle="Then set up your first workspace.">
      <form className="space-y-3" onSubmit={form.handleSubmit(onSubmit)} noValidate>
        <div className="space-y-1.5">
          <Label htmlFor="reg-name">First name (optional)</Label>
          <Input id="reg-name" autoComplete="given-name" {...form.register('firstName')} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="reg-email">Email</Label>
          <Input id="reg-email" type="email" autoComplete="email" {...form.register('email')} />
          {form.formState.errors.email && <p className="text-xs text-destructive">{form.formState.errors.email.message}</p>}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="reg-password">Password</Label>
          <Input id="reg-password" type="password" autoComplete="new-password" {...form.register('password')} />
          {form.formState.errors.password && <p className="text-xs text-destructive">{form.formState.errors.password.message}</p>}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="reg-confirm">Confirm password</Label>
          <Input id="reg-confirm" type="password" autoComplete="new-password" {...form.register('confirm')} />
          {form.formState.errors.confirm && <p className="text-xs text-destructive">{form.formState.errors.confirm.message}</p>}
        </div>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <Button type="submit" className="w-full" disabled={form.formState.isSubmitting}>
          {form.formState.isSubmitting && <Loader2 className="h-4 w-4 animate-spin" />}
          Create account
        </Button>
      </form>
      <p className="text-center text-sm">
        Already registered? <Link className="underline" to="/login">Sign in</Link>
      </p>
    </Shell>
  )
}

const onboardingSchema = z.object({
  name: z.string().min(1, 'Name is required').max(255),
  slug: z.string().min(2, 'At least 2 characters').max(60).regex(/^[a-z0-9][a-z0-9-]*$/, 'Lowercase letters, numbers and dashes'),
})
type OnboardingValues = z.infer<typeof onboardingSchema>

export function OnboardingPage() {
  const navigate = useNavigate()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<OnboardingValues>({ resolver: zodResolver(onboardingSchema), defaultValues: { name: '', slug: '' } })
  const slugify = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60)

  const onSubmit = async (v: OnboardingValues) => {
    setError(null)
    try {
      const { data } = await apiClient.post<{ id: string }>('/organizations', v)
      setActiveTenantId(data.id)
      navigate('/dashboard', { replace: true })
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <Shell title="Create your workspace" subtitle="A workspace holds your agents, workflows, knowledge and team.">
      <form className="space-y-3" onSubmit={form.handleSubmit(onSubmit)} noValidate>
        <div className="space-y-1.5">
          <Label htmlFor="ws-new-name">Workspace name</Label>
          <Input
            id="ws-new-name"
            {...form.register('name', {
              onChange: (e) => {
                if (!form.formState.dirtyFields.slug) form.setValue('slug', slugify(e.target.value))
              },
            })}
          />
          {form.formState.errors.name && <p className="text-xs text-destructive">{form.formState.errors.name.message}</p>}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="ws-new-slug">Identifier</Label>
          <Input id="ws-new-slug" {...form.register('slug')} />
          {form.formState.errors.slug && <p className="text-xs text-destructive">{form.formState.errors.slug.message}</p>}
        </div>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <Button type="submit" className="w-full" disabled={form.formState.isSubmitting}>
          Create workspace
        </Button>
      </form>
    </Shell>
  )
}
