import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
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
import { useCreateWorkflow, useWorkflows } from '@/features/workflows/api'
import { Loader2, Plus } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'

export function WorkflowListPage() {
  const { data: workflows, isLoading } = useWorkflows()
  const [dialogOpen, setDialogOpen] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const navigate = useNavigate()

  const { mutate: create, isPending } = useCreateWorkflow({
    onSuccess: (workflow) => {
      setDialogOpen(false)
      setName('')
      setDescription('')
      navigate(`/workflows/${workflow.id}`)
    },
  })

  return (
    <div className="mx-auto max-w-5xl p-8">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">Workflows</h1>
          <p className="text-sm text-muted-foreground">
            Build and manage visual agent workflows
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" onClick={() => navigate('/executions')}>
            Execution monitoring
          </Button>
          <Button variant="outline" onClick={() => navigate('/agents')}>
            Manage agents
          </Button>
          <Button onClick={() => setDialogOpen(true)}>
            <Plus className="h-4 w-4" />
            New workflow
          </Button>
        </div>
      </div>

      {isLoading && (
        <div className="flex justify-center py-16">
          <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        </div>
      )}

      {!isLoading && workflows?.length === 0 && (
        <div className="rounded-lg border border-dashed p-16 text-center text-sm text-muted-foreground">
          No workflows yet. Create your first one to get started.
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {workflows?.map((workflow) => (
          <Card
            key={workflow.id}
            className="cursor-pointer transition-shadow hover:shadow-md"
            onClick={() => navigate(`/workflows/${workflow.id}`)}
          >
            <CardHeader>
              <div className="flex items-center justify-between">
                <CardTitle>{workflow.name}</CardTitle>
                <Badge
                  variant={
                    workflow.status === 'published' ? 'success' : 'secondary'
                  }
                >
                  {workflow.status}
                </Badge>
              </div>
              <CardDescription>
                {workflow.description || 'No description'}
              </CardDescription>
            </CardHeader>
            <CardContent className="text-xs text-muted-foreground">
              Draft v{workflow.latestVersion}
              {workflow.publishedVersion
                ? ` · Published v${workflow.publishedVersion}`
                : ''}
            </CardContent>
            <CardFooter className="text-xs text-muted-foreground">
              Updated {new Date(workflow.updatedAt).toLocaleString()}
            </CardFooter>
          </Card>
        ))}
      </div>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogHeader>
          <DialogTitle>Create workflow</DialogTitle>
          <DialogDescription>
            Give your new workflow a name. You can edit everything else in
            the editor.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="new-workflow-name">Name</Label>
            <Input
              id="new-workflow-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="My workflow"
              autoFocus
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="new-workflow-description">Description</Label>
            <Textarea
              id="new-workflow-description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What does this workflow do?"
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setDialogOpen(false)}>
            Cancel
          </Button>
          <Button
            disabled={!name.trim() || isPending}
            onClick={() => create({ name: name.trim(), description })}
          >
            {isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            Create
          </Button>
        </DialogFooter>
      </Dialog>
    </div>
  )
}
