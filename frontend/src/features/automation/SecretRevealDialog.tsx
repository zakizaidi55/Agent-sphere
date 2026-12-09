import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Check, Copy } from 'lucide-react'
import { useState } from 'react'

/** Shows a webhook secret exactly once. The parent must drop the secret
 * from state on close; it is never retrievable from the API again. */
export function SecretRevealDialog({
  secret,
  onClose,
}: {
  secret: string | null
  onClose: () => void
}) {
  const [copied, setCopied] = useState(false)
  return (
    <Dialog open={!!secret} onOpenChange={(open) => !open && onClose()}>
      <DialogHeader>
        <DialogTitle>Webhook secret</DialogTitle>
        <DialogDescription>
          Copy this secret now. For security it is shown only once and cannot
          be retrieved later — rotate the secret if you lose it.
        </DialogDescription>
      </DialogHeader>
      <div className="flex items-center gap-2">
        <code
          data-testid="revealed-secret"
          className="flex-1 break-all rounded-md border bg-muted px-3 py-2 text-xs"
        >
          {secret}
        </code>
        <Button
          variant="outline"
          size="sm"
          aria-label="Copy secret"
          onClick={() => {
            if (secret) void navigator.clipboard?.writeText(secret)
            setCopied(true)
          }}
        >
          {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
        </Button>
      </div>
      <DialogFooter>
        <Button onClick={onClose}>I have saved it</Button>
      </DialogFooter>
    </Dialog>
  )
}
