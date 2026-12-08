import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { useAgents } from '@/features/agents/api'
import { Loader2, Plus, Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

export function AgentListPage() {
  const { data: agents, isLoading } = useAgents()
  const [query, setQuery] = useState('')

  const filtered = useMemo(() => {
    const source = agents ?? []
    const q = query.trim().toLowerCase()
    if (!q) return source
    return source.filter(
      (agent) =>
        agent.name.toLowerCase().includes(q) ||
        (agent.description ?? '').toLowerCase().includes(q),
    )
  }, [agents, query])

  return (
    <div className="mx-auto max-w-6xl p-8">
      <div className="mb-6 flex items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">Agents</h1>
          <p className="text-sm text-muted-foreground">
            Build reusable AI agents for workflow nodes.
          </p>
        </div>
        <Link to="/agents/new">
          <Button>
            <Plus className="h-4 w-4" />
            Create agent
          </Button>
        </Link>
      </div>

      <div className="mb-6 flex items-center gap-2 rounded-lg border px-3 py-2">
        <Search className="h-4 w-4 text-muted-foreground" />
        <Input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search agents"
          className="border-none shadow-none focus-visible:ring-0"
        />
      </div>

      {isLoading && (
        <div className="flex justify-center py-16">
          <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        </div>
      )}

      {!isLoading && filtered.length === 0 && (
        <div className="rounded-lg border border-dashed p-16 text-center text-sm text-muted-foreground">
          No agents found.
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        {filtered.map((agent) => (
          <Link to={`/agents/${agent.id}`} key={agent.id}>
            <Card className="h-full transition-shadow hover:shadow-md">
              <CardHeader>
                <div className="flex items-center justify-between gap-2">
                  <CardTitle className="line-clamp-1">{agent.name}</CardTitle>
                  <Badge variant={agent.status === 'published' ? 'success' : 'secondary'}>
                    {agent.status}
                  </Badge>
                </div>
                <CardDescription className="line-clamp-2">
                  {agent.description || 'No description'}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-1 text-xs text-muted-foreground">
                <p>Published version: {agent.published_version_number ?? 'none'}</p>
                <p>Updated: {new Date(agent.updated_at).toLocaleString()}</p>
                <p>Created by: {agent.created_by ?? 'unknown'}</p>
              </CardContent>
            </Card>
          </Link>
        ))}
      </div>
    </div>
  )
}
