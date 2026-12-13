import { useQuery } from '@tanstack/react-query'
import { Bot, Cog, LoaderCircle, PanelRight, PanelRightClose, Wrench, X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { api, projectPath } from '@/lib/api'
import { keys } from '@/lib/queries'
import { cn } from '@/lib/utils'

/** One line of the feed (step 40): an agent run with its steps, a tool call, or what our code did. */
export interface FeedEntry {
  kind: 'run' | 'tool' | 'code' | 'model'
  agent: string
  action?: string
  why?: string | null
  status?: 'running' | 'done' | 'failed'
  cost_usd?: number | null
  seconds?: number | null
  error?: string | null
  time?: string
  tool?: string
  arguments?: string
  result?: string
  steps?: FeedEntry[]
}

/** The feed shows the newest runs only; the Trace view has them all. */
const SHOWN = 15

function useActivity(name: string) {
  return useQuery({
    queryKey: keys.part(name, 'activity'),
    queryFn: () => api.get<FeedEntry[]>(projectPath(name, `/activity?limit=${SHOWN}`)),
  })
}

/** N8: "Activity (15)" stayed at 15 while runs were added: it was the limit, not a count. */
function activityLabel(count: number): string {
  return count >= SHOWN ? `Activity (the last ${SHOWN})` : `Activity (${count})`
}

function duration(seconds?: number | null): string {
  if (seconds == null) return ''
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} s`
  return `${Math.floor(seconds / 60)} min ${Math.round(seconds % 60)} s`
}

/**
 * What the agents did and what our code did, newest first (R7, step 40): each agent run
 * with its cost and time, and below it (folded) the model's tool calls and our checks'
 * verdicts in the order they happened. A run still going is open and grows as it works.
 */
export function Activity({
  name,
  beside,
  onBeside,
}: {
  name: string
  beside: boolean
  onBeside: (value: boolean) => void
}) {
  const list = useActivity(name).data ?? []
  return (
    <details className="border-t px-5 py-3 text-xs">
      <summary className="flex cursor-pointer items-center gap-2 text-muted-foreground">
        <span className="flex-1">{activityLabel(list.length)}</span>
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label={beside ? 'Show the activity here' : 'Show the activity beside'}
          title={beside ? 'Show the activity here' : 'Show the activity beside'}
          onClick={(event) => {
            event.preventDefault()
            onBeside(!beside)
          }}
        >
          {beside ? <PanelRightClose /> : <PanelRight />}
        </Button>
      </summary>
      <Feed entries={list} className="mt-2 max-h-64" />
    </details>
  )
}

/** The feed in a panel of its own on the right (step 40). */
export function ActivityBeside({ name, onClose }: { name: string; onClose: () => void }) {
  const list = useActivity(name).data ?? []
  return (
    <aside aria-label="Activity beside" className="flex min-h-0 flex-col rounded-2xl bg-card p-4 text-xs">
      <header className="mb-2 flex items-center gap-2">
        <h2 className="flex-1 text-sm font-medium">What the agents and our code do</h2>
        <Button variant="ghost" size="icon-xs" aria-label="Close the activity beside" onClick={onClose}>
          <X />
        </Button>
      </header>
      <Legend />
      <Feed entries={list} className="mt-2 min-h-0 flex-1" />
    </aside>
  )
}

function Legend() {
  return (
    <p className="flex flex-wrap gap-x-3 gap-y-1 text-muted-foreground">
      <span className="flex items-center gap-1">
        <Bot className="size-3.5 text-brand" /> the model
      </span>
      <span className="flex items-center gap-1">
        <Wrench className="size-3.5 text-brand" /> a tool the model called
      </span>
      <span className="flex items-center gap-1">
        <Cog className="size-3.5" /> our code
      </span>
    </p>
  )
}

function Feed({ entries, className }: { entries: FeedEntry[]; className?: string }) {
  if (!entries.length) return <p className="mt-2 text-muted-foreground">No agent has run yet.</p>
  return (
    <ul aria-label="Activity" className={cn('space-y-1.5 overflow-y-auto', className)}>
      {entries.map((entry, index) => (
        <Entry key={`${entry.time}-${index}`} entry={entry} />
      ))}
    </ul>
  )
}

function KindIcon({ entry }: { entry: FeedEntry }) {
  if (entry.status === 'running') {
    return <LoaderCircle className="mt-0.5 size-3.5 shrink-0 animate-spin text-brand" aria-label="running" />
  }
  const failed = entry.status === 'failed'
  if (entry.kind === 'tool')
    return <Wrench className="mt-0.5 size-3.5 shrink-0 text-brand" aria-label="a tool the model called" />
  if (entry.kind === 'code')
    return <Cog className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-label="our code" />
  return (
    <Bot
      className={cn('mt-0.5 size-3.5 shrink-0', failed ? 'text-destructive' : 'text-brand')}
      aria-label="the model"
    />
  )
}

function Entry({ entry }: { entry: FeedEntry }) {
  if (entry.kind === 'tool') {
    return (
      <li className="flex gap-2">
        <KindIcon entry={entry} />
        <span className="min-w-0 break-words">
          <code className="font-mono">{entry.tool}</code>
          {entry.arguments && <span className="text-muted-foreground"> {entry.arguments}</span>}
          {entry.result && <span className="block text-muted-foreground">→ {entry.result}</span>}
        </span>
      </li>
    )
  }
  const steps = entry.steps ?? []
  const running = entry.status === 'running'
  const failed = entry.status === 'failed'
  const facts = [
    entry.cost_usd != null && !running ? `$${entry.cost_usd.toFixed(4)}` : '',
    running ? '' : duration(entry.seconds),
  ].filter(Boolean)
  const line = (
    <span className="min-w-0 break-words">
      <span className="font-medium">{entry.agent}</span>: {entry.action}
      {failed && ' (failed)'}
      {facts.length > 0 && <span className="text-muted-foreground">, {facts.join(', ')}</span>}
      {entry.why && <span className="block text-muted-foreground">why: {entry.why}</span>}
      {entry.error && <span className="block text-destructive">error: {entry.error}</span>}
    </span>
  )
  return (
    <li className="space-y-1">
      <div className="flex gap-2">
        <KindIcon entry={entry} />
        {line}
      </div>
      {steps.length > 0 && (
        <details open={running} className="ml-5">
          <summary className="cursor-pointer text-muted-foreground">
            {steps.length} step(s): {steps.filter((s) => s.kind === 'tool').length} tool call(s),{' '}
            {steps.filter((s) => s.kind === 'code').length} by our code
          </summary>
          <ul className="mt-1 space-y-1 border-l pl-2">
            {steps.map((step, index) => (
              <Entry key={`${step.time}-${index}`} entry={step} />
            ))}
          </ul>
        </details>
      )}
    </li>
  )
}
