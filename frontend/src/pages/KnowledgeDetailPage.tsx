import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import {
  Dialog,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import {
  apiErrorMessage,
  useChunks,
  useDeleteDocument,
  useDeleteKb,
  useDocuments,
  useKbConfig,
  useKnowledgeBase,
  useReprocessDocument,
  useSearchKb,
  useUpdateKb,
  useUploadDocument,
} from '@/features/knowledge/api'
import {
  formatBytes,
  isBusy,
  pageLabel,
  parseRetrievalForm,
  statusTone,
} from '@/features/knowledge/helpers'
import type { KbDocumentRead, KnowledgeBaseRead, SearchResponse } from '@/types/knowledge'
import { Loader2, RefreshCw, Trash2, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

type Tab = 'documents' | 'retrieval' | 'search' | 'usage'
const TABS: { id: Tab; label: string }[] = [
  { id: 'documents', label: 'Documents' },
  { id: 'retrieval', label: 'Retrieval settings' },
  { id: 'search', label: 'Test search' },
  { id: 'usage', label: 'Usage' },
]
const fmt = (iso?: string | null) => (iso ? new Date(iso).toLocaleString() : '—')

function ChunksDialog({ kbId, doc, onClose }: { kbId: string; doc: KbDocumentRead; onClose: () => void }) {
  const [offset, setOffset] = useState(0)
  const { data, isLoading } = useChunks(kbId, doc.id, offset)
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogHeader>
        <DialogTitle>Chunks of {doc.filename}</DialogTitle>
        <DialogDescription>{data?.total ?? doc.chunkCount} chunks · model {doc.embeddingModel}</DialogDescription>
      </DialogHeader>
      <div className="max-h-[50vh] space-y-2 overflow-y-auto text-xs">
        {isLoading && <Loader2 className="h-4 w-4 animate-spin" />}
        {data?.items.map((c) => (
          <div key={c.id} className="rounded border p-2">
            <div className="mb-1 flex gap-2 text-muted-foreground">
              <span>#{c.chunkIndex}</span>
              {c.pageStart != null && <span>page {c.pageStart}{c.pageEnd && c.pageEnd !== c.pageStart ? `–${c.pageEnd}` : ''}</span>}
              {c.section && <span>§ {c.section}</span>}
              <span>{c.charCount} chars</span>
            </div>
            <p className="whitespace-pre-wrap">{c.content}</p>
          </div>
        ))}
      </div>
      <DialogFooter>
        <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 10))}>
          Previous
        </Button>
        <Button size="sm" variant="outline" disabled={offset + 10 >= (data?.total ?? 0)} onClick={() => setOffset(offset + 10)}>
          Next
        </Button>
        <Button onClick={onClose}>Close</Button>
      </DialogFooter>
    </Dialog>
  )
}

function Documents({ kb }: { kb: KnowledgeBaseRead }) {
  const { data: config } = useKbConfig()
  const { data, isLoading, error } = useDocuments(kb.id)
  const upload = useUploadDocument()
  const reprocess = useReprocessDocument()
  const del = useDeleteDocument()
  const input = useRef<HTMLInputElement>(null)
  const [msgs, setMsgs] = useState<string[]>([])
  const [viewing, setViewing] = useState<KbDocumentRead | null>(null)
  const [deleting, setDeleting] = useState<KbDocumentRead | null>(null)

  const onFiles = async (files: FileList | null) => {
    if (!files) return
    const errs: string[] = []
    for (const file of Array.from(files)) {
      try {
        await upload.mutateAsync({ kbId: kb.id, file })
      } catch (e) {
        errs.push(`${file.name}: ${apiErrorMessage(e)}`)
      }
    }
    setMsgs(errs)
    if (input.current) input.current.value = ''
  }

  return (
    <div className="space-y-3">
      <div className="rounded-md border border-dashed p-4 text-sm">
        <div className="flex items-center justify-between gap-3">
          <div>
            <p className="font-medium">Upload documents</p>
            <p className="text-xs text-muted-foreground">
              {config
                ? `${config.supportedExtensions.join(', ')} · up to ${formatBytes(config.maxFileBytes)} each`
                : 'Loading limits…'}
              {config && !config.ocr.supported && ` · ${config.ocr.note}`}
            </p>
          </div>
          <Button onClick={() => input.current?.click()} disabled={upload.isPending}>
            {upload.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
            Choose files
          </Button>
          <input
            ref={input}
            type="file"
            multiple
            hidden
            aria-label="Upload files"
            accept={config?.supportedExtensions.join(',')}
            onChange={(e) => onFiles(e.target.files)}
          />
        </div>
        {msgs.map((m) => (
          <p key={m} role="alert" className="mt-2 text-xs text-destructive">
            {m}
          </p>
        ))}
      </div>

      {isLoading && <Loader2 className="h-5 w-5 animate-spin" />}
      {error && <p role="alert" className="text-sm text-destructive">{apiErrorMessage(error)}</p>}
      {data && data.items.length === 0 && (
        <Card>
          <CardContent className="p-6 text-center text-sm text-muted-foreground">
            No documents yet.
          </CardContent>
        </Card>
      )}
      {data && data.items.length > 0 && (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-sm">
            <thead className="bg-muted text-left text-xs">
              <tr>
                <th className="p-2">File</th>
                <th className="p-2">Status</th>
                <th className="p-2">Size</th>
                <th className="p-2">Chunks</th>
                <th className="p-2">Processed</th>
                <th className="p-2 text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((d) => (
                <tr key={d.id} className="border-t align-top">
                  <td className="p-2">
                    <p className="font-medium">{d.filename}</p>
                    {d.status === 'failed' && (
                      <p className="max-w-md text-xs text-destructive" data-testid="doc-error">
                        {d.errorCode}: {d.errorMessage}
                      </p>
                    )}
                    {d.status === 'pending' && d.errorMessage && (
                      <p className="max-w-md text-xs text-amber-600">retrying: {d.errorMessage}</p>
                    )}
                  </td>
                  <td className="p-2">
                    <Badge variant={statusTone(d.status)}>
                      {isBusy(d.status) && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                      {d.status}
                    </Badge>
                  </td>
                  <td className="p-2 text-xs">{formatBytes(d.sizeBytes)}</td>
                  <td className="p-2 text-xs">
                    {d.chunkCount}
                    {d.pageCount ? ` · ${d.pageCount} pages` : ''}
                  </td>
                  <td className="p-2 text-xs">{fmt(d.processedAt)}</td>
                  <td className="space-x-1 p-2 text-right">
                    {d.status === 'ready' && (
                      <Button size="sm" variant="outline" onClick={() => setViewing(d)}>
                        Chunks
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="outline"
                      aria-label={`Reprocess ${d.filename}`}
                      disabled={reprocess.isPending}
                      onClick={() => reprocess.mutate({ kbId: kb.id, docId: d.id })}
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                    </Button>
                    <Button
                      size="sm"
                      variant="destructive"
                      aria-label={`Delete ${d.filename}`}
                      onClick={() => setDeleting(d)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {reprocess.error && (
        <p role="alert" className="text-xs text-destructive">{apiErrorMessage(reprocess.error)}</p>
      )}
      {viewing && <ChunksDialog kbId={kb.id} doc={viewing} onClose={() => setViewing(null)} />}
      {deleting && (
        <Dialog open onOpenChange={(o) => !o && setDeleting(null)}>
          <DialogHeader>
            <DialogTitle>Delete “{deleting.filename}”?</DialogTitle>
            <DialogDescription>
              The file and all of its chunks and vectors are removed. Agents will no longer find it.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleting(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={async () => {
                await del.mutateAsync({ kbId: kb.id, docId: deleting.id })
                setDeleting(null)
              }}
            >
              Delete document
            </Button>
          </DialogFooter>
        </Dialog>
      )}
    </div>
  )
}

function RetrievalSettingsForm({ kb }: { kb: KnowledgeBaseRead }) {
  const { data: config } = useKbConfig()
  const update = useUpdateKb()
  const s = kb.retrievalSettings
  const d = config?.defaults
  const [raw, setRaw] = useState<Record<string, string>>({
    chunkStrategy: s.chunkStrategy ?? '',
    chunkSize: s.chunkSize != null ? String(s.chunkSize) : '',
    chunkOverlap: s.chunkOverlap != null ? String(s.chunkOverlap) : '',
    topK: s.topK != null ? String(s.topK) : '',
    similarityThreshold: s.similarityThreshold != null ? String(s.similarityThreshold) : '',
    rerank: s.rerank ?? '',
  })
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [notice, setNotice] = useState<string | null>(null)
  const [apiError, setApiError] = useState<string | null>(null)
  const set = (k: string, v: string) => setRaw({ ...raw, [k]: v })

  const field = (key: string, label: string, hint?: string) => (
    <div className="space-y-1.5">
      <Label htmlFor={`rs-${key}`}>{label}</Label>
      <Input
        id={`rs-${key}`}
        inputMode="decimal"
        value={raw[key]}
        placeholder={hint}
        onChange={(e) => set(key, e.target.value)}
      />
      {errors[key] && <p className="text-xs text-destructive">{errors[key]}</p>}
    </div>
  )

  return (
    <form
      className="space-y-4"
      onSubmit={async (e) => {
        e.preventDefault()
        setNotice(null)
        setApiError(null)
        const parsed = parseRetrievalForm(raw, config?.maxTopK ?? 20)
        setErrors(parsed.errors)
        if (!parsed.settings) return
        try {
          const kbNew = await update.mutateAsync({ id: kb.id, retrievalSettings: parsed.settings })
          setNotice(
            kbNew.reprocessRecommended
              ? 'Saved. Chunking changed: reprocess existing documents to apply it.'
              : 'Saved.',
          )
        } catch (err) {
          setApiError(apiErrorMessage(err))
        }
      }}
    >
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="rs-chunkStrategy">Chunking strategy</Label>
          <Select id="rs-chunkStrategy" value={raw.chunkStrategy} onChange={(e) => set('chunkStrategy', e.target.value)}>
            <option value="">Default ({d?.chunkStrategy ?? 'recursive'})</option>
            <option value="recursive">Recursive (paragraph / sentence aware)</option>
            <option value="fixed">Fixed window</option>
          </Select>
        </div>
        {field('chunkSize', 'Chunk size (characters)', String(d?.chunkSize ?? 1000))}
        {field('chunkOverlap', 'Chunk overlap (characters)', String(d?.chunkOverlap ?? 150))}
        {field('topK', 'Top-K results', String(d?.topK ?? 5))}
        {field('similarityThreshold', 'Similarity threshold (0–1)', String(d?.similarityThreshold ?? 0.3))}
        <div className="space-y-1.5">
          <Label htmlFor="rs-rerank">Reranking</Label>
          <Select id="rs-rerank" value={raw.rerank} onChange={(e) => set('rerank', e.target.value)}>
            <option value="">Default (none)</option>
            <option value="none">None</option>
            <option value="lexical">Lexical boost</option>
          </Select>
        </div>
      </div>
      <p className="text-xs text-muted-foreground">
        Only passages at or above the threshold are returned — results are never padded to reach Top-K.
        Empty fields use the defaults.
      </p>
      {apiError && <p role="alert" className="text-sm text-destructive">{apiError}</p>}
      {notice && <p role="status" className="text-sm text-green-600">{notice}</p>}
      <Button type="submit" disabled={update.isPending}>
        Save settings
      </Button>
    </form>
  )
}

function TestSearch({ kb }: { kb: KnowledgeBaseRead }) {
  const search = useSearchKb()
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<SearchResponse | null>(null)
  return (
    <div className="space-y-3">
      <form
        className="flex gap-2"
        onSubmit={async (e) => {
          e.preventDefault()
          setResult(await search.mutateAsync({ kbId: kb.id, query }).catch(() => null))
        }}
      >
        <Input aria-label="Search query" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Ask something your documents should answer…" />
        <Button type="submit" disabled={!query.trim() || search.isPending}>
          {search.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
          Search
        </Button>
      </form>
      {search.error && <p role="alert" className="text-sm text-destructive">{apiErrorMessage(search.error)}</p>}
      {result && !kb.enabled && (
        <p className="text-xs text-amber-600">This knowledge base is disabled: agents will not receive results.</p>
      )}
      {result && result.results.length === 0 && (
        <Card>
          <CardContent className="p-4 text-sm text-muted-foreground" data-testid="no-results">
            No passages scored above the threshold ({result.threshold}). An agent would tell the user the
            knowledge base does not contain this information.
          </CardContent>
        </Card>
      )}
      {result?.results.map((r) => (
        <Card key={r.chunkId}>
          <CardContent className="space-y-1 p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <Badge variant="outline">[{r.citation}]</Badge>
              <span className="font-medium">{r.filename}</span>
              <span className="text-muted-foreground">{pageLabel(r.page)}</span>
              {r.section && <span className="text-muted-foreground">§ {r.section}</span>}
              <span className="ml-auto text-muted-foreground">score {r.score.toFixed(3)}</span>
            </div>
            <p className="whitespace-pre-wrap text-xs">{r.text}</p>
          </CardContent>
        </Card>
      ))}
    </div>
  )
}

function Usage({ kb }: { kb: KnowledgeBaseRead }) {
  const { data: config } = useKbConfig()
  return (
    <div className="space-y-4 text-sm">
      <dl className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {[
          ['Documents', kb.documentCount],
          ['Chunks', kb.chunkCount],
          ['Storage', formatBytes(kb.storageBytes)],
          ['Last processed', fmt(kb.lastProcessedAt)],
        ].map(([k, v]) => (
          <div key={String(k)} className="rounded border p-3">
            <dt className="text-xs text-muted-foreground">{k}</dt>
            <dd className="font-medium">{v}</dd>
          </div>
        ))}
      </dl>
      <p className="text-xs text-muted-foreground">
        Embeddings: {config ? `${config.embedding.provider} · ${config.embedding.model} · ${config.embedding.dimensions} dimensions` : '…'}
      </p>
      <div>
        <h3 className="mb-1 text-sm font-semibold">Agents using this knowledge base</h3>
        {!kb.assignedAgents?.length ? (
          <p className="text-xs text-muted-foreground">No agent has this knowledge base assigned.</p>
        ) : (
          <ul className="space-y-1">
            {kb.assignedAgents.map((a) => (
              <li key={a.agentId}>
                <Link className="underline" to={`/agents/${a.agentId}`}>
                  {a.name}
                </Link>{' '}
                <span className="text-xs text-muted-foreground">({a.versions} version(s))</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

export function KnowledgeDetailPage() {
  const { kbId } = useParams<{ kbId: string }>()
  const navigate = useNavigate()
  const { data: kb, isLoading, error } = useKnowledgeBase(kbId)
  const update = useUpdateKb()
  const del = useDeleteKb()
  const [tab, setTab] = useState<Tab>('documents')
  const [confirmDelete, setConfirmDelete] = useState(false)

  if (isLoading) return <div className="p-8"><Loader2 className="h-5 w-5 animate-spin" /></div>
  if (error || !kb)
    return (
      <div className="p-8">
        <p role="alert" className="text-sm text-destructive">{error ? apiErrorMessage(error) : 'Not found'}</p>
        <Link className="text-sm underline" to="/knowledge">Back to knowledge bases</Link>
      </div>
    )

  return (
    <div className="mx-auto max-w-5xl p-8">
      <Link className="text-xs text-muted-foreground underline" to="/knowledge">
        ← Knowledge bases
      </Link>
      <div className="mb-4 mt-1 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{kb.name}</h1>
          {kb.description && <p className="text-sm text-muted-foreground">{kb.description}</p>}
          <div className="mt-2 flex gap-2">
            <Badge variant={statusTone(kb.status)}>{kb.status}</Badge>
            <Badge variant={kb.enabled ? 'outline' : 'secondary'}>{kb.enabled ? 'enabled' : 'disabled'}</Badge>
            <span className="text-xs text-muted-foreground">
              {kb.documentCount} documents · {kb.chunkCount} chunks · {formatBytes(kb.storageBytes)}
            </span>
          </div>
        </div>
        <div className="flex gap-2">
          <Button
            variant="outline"
            disabled={update.isPending}
            onClick={() => update.mutate({ id: kb.id, enabled: !kb.enabled })}
          >
            {kb.enabled ? 'Disable' : 'Enable'}
          </Button>
          <Button variant="destructive" onClick={() => setConfirmDelete(true)}>
            Delete
          </Button>
        </div>
      </div>
      <div role="tablist" className="mb-4 flex gap-1 border-b">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={tab === t.id}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${tab === t.id ? 'border-primary font-medium' : 'border-transparent text-muted-foreground'}`}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === 'documents' && <Documents kb={kb} />}
      {tab === 'retrieval' && <RetrievalSettingsForm kb={kb} />}
      {tab === 'search' && <TestSearch kb={kb} />}
      {tab === 'usage' && <Usage kb={kb} />}

      {confirmDelete && (
        <Dialog open onOpenChange={(o) => !o && setConfirmDelete(false)}>
          <DialogHeader>
            <DialogTitle>Delete “{kb.name}”?</DialogTitle>
            <DialogDescription>
              All {kb.documentCount} documents, their chunks and vectors are permanently deleted and
              agents lose access to this knowledge base.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmDelete(false)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={async () => {
                await del.mutateAsync(kb.id)
                navigate('/knowledge')
              }}
            >
              Delete knowledge base
            </Button>
          </DialogFooter>
        </Dialog>
      )}
    </div>
  )
}
