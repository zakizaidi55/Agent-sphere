import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { useConnections, useToolCatalog } from '@/features/tools/api'
import {
  boolSettingKeys,
  listSettingKeys,
  newToolDraft,
} from '@/features/tools/helpers'
import type { AgentToolDraft, ToolRead } from '@/types/tools'
import { Link } from 'react-router-dom'

const SETTING_LABELS: Record<string, string> = {
  allowedRepos: 'Allowed repositories (owner/name, comma separated; empty = all accessible)',
  allowedChannels: 'Allowed Slack channel IDs (required to use Slack tools)',
  allowedFolderIds: 'Allowed Drive folder IDs (empty = everything the account can see)',
  allowedRecipientDomains: 'Allowed recipient domains (empty = no restriction)',
  allowedRecipients: 'Allowed recipient addresses',
  internalDomains: 'Internal domains (other recipients count as external)',
  allowedHosts: 'Allowed hosts',
  allowedMethods: 'Allowed HTTP methods (default GET)',
  allowBroadcastMentions: 'Allow @channel / @here',
}

export function AgentToolsEditor({
  value,
  onChange,
}: {
  value: AgentToolDraft[]
  onChange: (next: AgentToolDraft[]) => void
}) {
  const { data: catalog, isLoading, error } = useToolCatalog()
  const { data: connections } = useConnections()
  const tools = catalog?.tools ?? []

  const update = (key: string, patch: Partial<AgentToolDraft>) =>
    onChange(value.map((d) => (d.toolKey === key ? { ...d, ...patch } : d)))

  const toggle = (tool: ToolRead, enabled: boolean) =>
    onChange(
      enabled ? [...value, newToolDraft(tool)] : value.filter((d) => d.toolKey !== tool.key),
    )

  if (isLoading) return <p className="text-sm text-muted-foreground">Loading tools…</p>
  if (error)
    return (
      <p role="alert" className="text-sm text-destructive">
        Could not load the tool catalog.
      </p>
    )

  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        Agents can only use the tools enabled here. The backend re-checks every call
        (permissions, connection, limits, approval) at execution time.{' '}
        <Link className="underline" to="/tools">
          Manage connections
        </Link>
      </p>
      {tools.map((tool) => {
        const draft = value.find((d) => d.toolKey === tool.key)
        const providerConns = (connections ?? []).filter(
          (c) => c.provider === tool.provider && c.status === 'active',
        )
        return (
          <div key={tool.key} className="rounded-md border p-3">
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-1"
                aria-label={`Enable ${tool.name}`}
                checked={!!draft}
                onChange={(e) => toggle(tool, e.target.checked)}
              />
              <span className="flex-1">
                <span className="font-medium">{tool.name}</span>{' '}
                <span className="font-mono text-xs text-muted-foreground">{tool.key}</span>
                <span className="block text-xs text-muted-foreground">{tool.description}</span>
              </span>
              {tool.risk !== 'read' && <Badge variant="warning">can change data</Badge>}
            </label>

            {draft && (
              <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
                {tool.provider && (
                  <div className="space-y-1.5">
                    <Label htmlFor={`conn-${tool.key}`}>Connection</Label>
                    <Select
                      id={`conn-${tool.key}`}
                      value={draft.connectionId}
                      onChange={(e) => update(tool.key, { connectionId: e.target.value })}
                    >
                      <option value="">Select a {tool.provider} connection…</option>
                      {providerConns.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name}
                          {c.scope === 'user' ? ' (personal)' : ''}
                        </option>
                      ))}
                    </Select>
                    {providerConns.length === 0 && (
                      <p className="text-xs text-amber-600">
                        No active {tool.provider} connection yet — connect one first.
                      </p>
                    )}
                  </div>
                )}
                <div className="space-y-1.5">
                  <Label htmlFor={`access-${tool.key}`}>Access</Label>
                  <Select
                    id={`access-${tool.key}`}
                    value={draft.access}
                    onChange={(e) =>
                      update(tool.key, { access: e.target.value as AgentToolDraft['access'] })
                    }
                  >
                    <option value="read_only">Read only</option>
                    <option value="read_write">Read and write</option>
                  </Select>
                  {tool.risk !== 'read' && draft.access === 'read_only' && (
                    <p className="text-xs text-muted-foreground">
                      This tool changes data and is blocked until write access is granted.
                    </p>
                  )}
                </div>
                {listSettingKeys(tool).map((key) => (
                  <div key={key} className="space-y-1.5 md:col-span-2">
                    <Label htmlFor={`set-${tool.key}-${key}`}>{SETTING_LABELS[key] ?? key}</Label>
                    <Input
                      id={`set-${tool.key}-${key}`}
                      value={draft.settings[key] ?? ''}
                      onChange={(e) =>
                        update(tool.key, { settings: { ...draft.settings, [key]: e.target.value } })
                      }
                    />
                  </div>
                ))}
                {boolSettingKeys(tool).map((key) => (
                  <label key={key} className="flex items-center gap-2 text-sm md:col-span-2">
                    <input
                      type="checkbox"
                      checked={draft.settings[key] === 'true'}
                      onChange={(e) =>
                        update(tool.key, {
                          settings: { ...draft.settings, [key]: e.target.checked ? 'true' : '' },
                        })
                      }
                    />
                    {SETTING_LABELS[key] ?? key}
                  </label>
                ))}
                <div className="space-y-1.5">
                  <Label htmlFor={`appr-${tool.key}`}>Human approval</Label>
                  <Select
                    id={`appr-${tool.key}`}
                    value={draft.approvalMode}
                    onChange={(e) =>
                      update(tool.key, {
                        approvalMode: e.target.value as AgentToolDraft['approvalMode'],
                      })
                    }
                  >
                    <option value="">Default (policy for write tools, none for read)</option>
                    <option value="never">Never</option>
                    <option value="policy">Policy (e.g. external email recipients)</option>
                    <option value="always">Every call</option>
                  </Select>
                </div>
                {draft.approvalMode && draft.approvalMode !== 'never' && (
                  <div className="space-y-1.5">
                    <Label htmlFor={`roles-${tool.key}`}>Approver roles (default owner, admin)</Label>
                    <Input
                      id={`roles-${tool.key}`}
                      value={draft.approverRoles}
                      onChange={(e) => update(tool.key, { approverRoles: e.target.value })}
                      placeholder="owner, admin"
                    />
                  </div>
                )}
                <div className="space-y-1.5">
                  <Label htmlFor={`max-${tool.key}`}>Max calls per run</Label>
                  <Input
                    id={`max-${tool.key}`}
                    type="number"
                    min={1}
                    max={25}
                    value={draft.maxCalls}
                    onChange={(e) => update(tool.key, { maxCalls: e.target.value })}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor={`to-${tool.key}`}>Timeout (seconds)</Label>
                  <Input
                    id={`to-${tool.key}`}
                    type="number"
                    min={1}
                    max={60}
                    value={draft.timeoutSeconds}
                    onChange={(e) => update(tool.key, { timeoutSeconds: e.target.value })}
                  />
                </div>
              </div>
            )}
          </div>
        )
      })}
      {value.length > 0 && (
        <Button type="button" variant="ghost" size="sm" onClick={() => onChange([])}>
          Disable all tools
        </Button>
      )}
    </div>
  )
}
