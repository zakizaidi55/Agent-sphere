export interface WorkspaceRead {
  id: string
  name: string
  slug: string
  description: string | null
  status: 'active' | 'suspended' | 'archived'
  role: string
  memberCount: number
  createdAt: string
  updatedAt: string
  plan: { key: string; name: string; status: string }
  /** The caller's permission names (display only; the backend enforces them). */
  permissions: string[]
  user: { id: string; email: string | null; name: string | null }
}

export interface OrganizationRead {
  id: string
  name: string
  slug: string
  description: string | null
  status: string
  role: string
}

export interface MemberRead {
  id: string
  userId: string
  email: string
  firstName: string | null
  lastName: string | null
  roleName: string
  status: 'active' | 'invited' | 'suspended'
  joinedAt: string | null
}

export interface InvitationRead {
  id: string
  email: string
  roleName: string
  status: 'pending' | 'expired' | 'accepted' | 'revoked' | 'declined'
  expiresAt: string
  createdAt: string
}

export interface AuditEntry {
  id: string
  action: string
  resourceType: string
  resourceId: string | null
  userId: string | null
  metadata: Record<string, unknown>
  createdAt: string
}

export type UsageLevel = 'ok' | 'warning' | 'critical' | 'exceeded'

export interface ResourceUsage {
  resource: string
  kind: 'static' | 'monthly' | 'lease'
  used: number
  reserved: number
  limit: number | null
  remaining: number | null
  percent: number | null
  level: UsageLevel
}

export interface UsageSummary {
  plan: {
    key: string
    name: string
    status: string
    features: { providers?: string[] }
    thresholds: number[]
    overrides: Record<string, number | null>
  }
  periodStart: string
  periodEnd: string
  resources: ResourceUsage[]
  sources: Record<string, Record<string, number>>
  cost: { estimatedUsd: number; providerReportedUsd: number; pricingConfigured: boolean }
  warnings: { resource: string; threshold: number; at: string }[]
}

export interface SeriesPoint {
  periodStart: string
  resourceType: string
  source: string
  quantity: number
  events: number
  costUsd: number | null
}

export interface UsageEventRead {
  id: string
  resourceType: string
  quantity: number
  unit: string
  source: 'provider' | 'estimated' | 'measured'
  occurredAt: string
  resourceId: string | null
  costUsd: number | null
  costSource: string | null
}

export interface PlanRead {
  key: string
  name: string
  description: string | null
  limits: Record<string, number | null>
  features: { providers?: string[] }
  warningThresholds: number[]
  sortOrder: number
}

export interface PlansResponse {
  plans: PlanRead[]
  currentPlanKey: string
  limitKeys: string[]
  billing: { paymentProviderConfigured: boolean; selfServicePlanChange: boolean; message: string }
}

export interface SubscriptionRead {
  current: { planKey: string; planName: string; status: string; effectiveAt: string | null; limitOverrides: Record<string, number | null> }
  history: { id: string; planKey: string; status: string; isCurrent: boolean; effectiveAt: string; endsAt: string | null; reason: string | null }[]
}
