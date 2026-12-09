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
import { Textarea } from '@/components/ui/textarea'
import {
  apiErrorMessage,
  useCreateKb,
  useKbConfig,
  useKnowledgeBases,
} from '@/features/knowledge/api'
import { formatBytes, statusTone } from '@/features/knowledge/helpers'
import { BookOpen, Loader2, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

function CreateDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate()
  const create = useCreateKb()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [error, setError] = useState<string | null>(null)
  if (!open) return null
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogHeader>
        <DialogTitle>New knowledge base</DialogTitle>
        <DialogDescription>
          A collection of documents your agents can search. You can tune retrieval later.
        </DialogDescription>
      </DialogHeader>
      <div className="space-y-3">
        <div className="space-y-1.5">
          <Label htmlFor="kb-name">Name</Label>
          <Input id="kb-name" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="kb-desc">Description</Label>
          <Textarea id="kb-desc" value={description} onChange={(e) => setDescription(e.target.value)} />
        </div>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button
          disabled={!name.trim() || create.isPending}
          onClick={async () => {
            setError(null)
            try {
              const kb = await create.mutateAsync({ name: name.trim(), description: description || undefined })
              onClose()
              navigate(`/knowledge/${kb.id}`)
            } catch (e) {
              setError(apiErrorMessage(e))
            }
          }}
        >
          {create.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
          Create
        </Button>
      </DialogFooter>
    </Dialog>
  )
}

export function KnowledgePage() {
  const { data, isLoading, error } = useKnowledgeBases()
  const { data: config } = useKbConfig()
  const [open, setOpen] = useState(false)

  return (
    <div className="mx-auto max-w-5xl p-8">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">Knowledge bases</h1>
          <p className="text-sm text-muted-foreground">
            Documents your agents can search and cite.
          </p>
        </div>
        <Button onClick={() => setOpen(true)}>
          <Plus className="h-4 w-4" />
          New knowledge base
        </Button>
      </div>

      {config && !config.embedding.configured && (
        <div role="alert" className="mb-4 rounded-md border border-amber-500/50 bg-amber-500/10 p-3 text-sm">
          Embeddings are not configured on the server, so documents cannot be indexed yet:{' '}
          {config.embedding.error}
        </div>
      )}

      {isLoading && <Loader2 className="h-5 w-5 animate-spin" />}
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {apiErrorMessage(error)}
        </p>
      )}
      {data && data.length === 0 && (
        <Card>
          <CardContent className="p-8 text-center text-sm text-muted-foreground">
            <BookOpen className="mx-auto mb-2 h-5 w-5" />
            No knowledge bases yet. Create one and upload PDF, DOCX, TXT, Markdown or CSV files.
          </CardContent>
        </Card>
      )}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {data?.map((kb) => (
          <Link key={kb.id} to={`/knowledge/${kb.id}`} aria-label={`Open ${kb.name}`}>
            <Card className="h-full transition-colors hover:bg-muted/40">
              <CardContent className="space-y-2 p-4">
                <div className="flex items-start justify-between gap-2">
                  <p className="font-medium">{kb.name}</p>
                  <div className="flex gap-1">
                    {!kb.enabled && <Badge variant="secondary">disabled</Badge>}
                    <Badge variant={statusTone(kb.status)}>{kb.status}</Badge>
                  </div>
                </div>
                {kb.description && (
                  <p className="line-clamp-2 text-sm text-muted-foreground">{kb.description}</p>
                )}
                <dl className="grid grid-cols-3 gap-2 text-xs">
                  <div>
                    <dt className="text-muted-foreground">Documents</dt>
                    <dd className="font-medium">{kb.documentCount}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">Chunks</dt>
                    <dd className="font-medium">{kb.chunkCount}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">Storage</dt>
                    <dd className="font-medium">{formatBytes(kb.storageBytes)}</dd>
                  </div>
                </dl>
                {kb.failedCount > 0 && (
                  <p className="text-xs text-destructive">{kb.failedCount} document(s) failed to process</p>
                )}
              </CardContent>
            </Card>
          </Link>
        ))}
      </div>
      <CreateDialog open={open} onClose={() => setOpen(false)} />
    </div>
  )
}
