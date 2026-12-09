import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useKnowledgeBases } from '@/features/knowledge/api'
import type { AgentKbDraft } from '@/types/knowledge'
import { Link } from 'react-router-dom'

export function AgentKnowledgeEditor({
  value,
  onChange,
  autoRetrieve = true,
  onAutoRetrieveChange,
}: {
  value: AgentKbDraft[]
  onChange: (next: AgentKbDraft[]) => void
  autoRetrieve?: boolean
  onAutoRetrieveChange?: (v: boolean) => void
}) {
  const { data: kbs, isLoading, error } = useKnowledgeBases()
  if (isLoading) return <p className="text-sm text-muted-foreground">Loading knowledge bases…</p>
  if (error)
    return (
      <p role="alert" className="text-sm text-destructive">
        Could not load knowledge bases.
      </p>
    )
  const update = (id: string, patch: Partial<AgentKbDraft>) =>
    onChange(value.map((d) => (d.knowledgeBaseId === id ? { ...d, ...patch } : d)))

  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        The agent can search <strong>only</strong> the knowledge bases selected here, and the backend
        re-checks access on every search.{' '}
        <Link className="underline" to="/knowledge">
          Manage knowledge bases
        </Link>
      </p>
      {value.length > 0 && onAutoRetrieveChange && (
        <label className="flex items-start gap-2 rounded-md border p-3 text-sm">
          <input
            type="checkbox"
            className="mt-1"
            checked={autoRetrieve}
            onChange={(e) => onAutoRetrieveChange(e.target.checked)}
          />
          <span>
            <span className="font-medium">Always search before answering (recommended)</span>
            <span className="block text-xs text-muted-foreground">
              Runs a search on the task before the first model turn, so answers are grounded even if the
              model forgets to call the search tool. The model can still search again.
            </span>
          </span>
        </label>
      )}
      {kbs?.length === 0 && (
        <p className="text-sm text-muted-foreground">No knowledge bases exist yet — create one first.</p>
      )}
      {kbs?.map((kb) => {
        const draft = value.find((d) => d.knowledgeBaseId === kb.id)
        return (
          <div key={kb.id} className="rounded-md border p-3">
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-1"
                aria-label={`Use ${kb.name}`}
                checked={!!draft}
                onChange={(e) =>
                  onChange(
                    e.target.checked
                      ? [...value, { knowledgeBaseId: kb.id, topK: '', similarityThreshold: '' }]
                      : value.filter((d) => d.knowledgeBaseId !== kb.id),
                  )
                }
              />
              <span className="flex-1">
                <span className="font-medium">{kb.name}</span>
                <span className="block text-xs text-muted-foreground">
                  {kb.documentCount} documents · {kb.chunkCount} chunks
                </span>
              </span>
              {!kb.enabled && <Badge variant="secondary">disabled</Badge>}
              {kb.status === 'processing' && <Badge variant="warning">processing</Badge>}
            </label>
            {draft && (
              <div className="mt-3 grid grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <Label htmlFor={`kb-topk-${kb.id}`}>Top-K (override)</Label>
                  <Input
                    id={`kb-topk-${kb.id}`}
                    type="number"
                    min={1}
                    value={draft.topK}
                    placeholder={String(kb.retrievalSettings.topK ?? 5)}
                    onChange={(e) => update(kb.id, { topK: e.target.value })}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor={`kb-thr-${kb.id}`}>Similarity threshold (override)</Label>
                  <Input
                    id={`kb-thr-${kb.id}`}
                    type="number"
                    step="0.05"
                    min={0}
                    max={1}
                    value={draft.similarityThreshold}
                    placeholder={String(kb.retrievalSettings.similarityThreshold ?? 0.3)}
                    onChange={(e) => update(kb.id, { similarityThreshold: e.target.value })}
                  />
                </div>
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
