import { Select } from '@/components/ui/select'
import { apiErrorMessage, switchWorkspace, useOrganizations } from '@/features/workspace/api'
import { getActiveTenantId } from '@/lib/api-client'
import { useState } from 'react'

/** Lists the workspaces the user belongs to; switching is verified by the backend. */
export function WorkspaceSwitcher() {
  const { data: orgs } = useOrganizations()
  const [error, setError] = useState<string | null>(null)
  if (!orgs || orgs.length === 0) return null
  // Deliberately independent of the /workspace query: this control must keep working (and must not
  // retrigger that query) precisely when /workspace fails, e.g. for an inactive or forbidden workspace.
  const stored = getActiveTenantId()
  const activeId = orgs.find((o) => o.id === stored)?.id ?? orgs[0].id
  return (
    <div className="flex items-center gap-2">
      <label htmlFor="ws-switch" className="text-xs text-muted-foreground">
        Workspace
      </label>
      <Select
        id="ws-switch"
        className="h-8 w-auto min-w-40"
        value={activeId}
        onChange={async (e) => {
          setError(null)
          try {
            await switchWorkspace(e.target.value)
          } catch (err) {
            setError(apiErrorMessage(err))
          }
        }}
      >
        {orgs.map((o) => (
          <option key={o.id} value={o.id}>
            {o.name} ({o.role})
          </option>
        ))}
      </Select>
      {error && <span role="alert" className="text-xs text-destructive">{error}</span>}
    </div>
  )
}
