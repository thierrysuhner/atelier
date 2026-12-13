import { useQuery } from '@tanstack/react-query'
import { Bug, MessageSquarePlus, Trash2, TriangleAlert } from 'lucide-react'
import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { api, projectPath } from '@/lib/api'
import { draftInChat, reference } from '@/lib/chat-draft'
import { keys, useAction } from '@/lib/queries'
import { cn } from '@/lib/utils'

export interface SessionSummary {
  id: string
  started: number | null
  ended: number | null
  steps: number
  problems: number
}

interface SessionEvent {
  n?: number
  time: number
  source: string
  kind?: string
  service?: string
  line?: string
  text: string | null
  problem?: boolean
}

/**
 * Recorded sessions (step 27): what you did while trying the running software. Select
 * steps and report a bug or ask for a change: the chat gets "@S3#10-14", and the agents
 * get what happened then (the requests, their answers, the services' logs).
 */
export function Sessions({ name }: { name: string }) {
  const list = useQuery({
    queryKey: keys.part(name, 'sessions'),
    queryFn: () => api.get<SessionSummary[]>(projectPath(name, '/sessions')),
    refetchInterval: 5000,
  })
  const [open, setOpen] = useState<string | null>(null)
  const sessions = list.data ?? []
  if (!sessions.length) return null
  const shown = sessions.find((session) => session.id === open)?.id ?? sessions[0].id
  return (
    <section aria-label="Recorded sessions" className="space-y-3 rounded-2xl bg-card p-5">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="mr-2 font-medium">Recorded sessions</h2>
        {sessions.map((session) => (
          <Button
            key={session.id}
            size="xs"
            variant={session.id === shown ? 'default' : 'secondary'}
            onClick={() => setOpen(session.id)}
          >
            {session.id}, {session.steps} steps
            {session.problems > 0 && <TriangleAlert className="text-warning" />}
          </Button>
        ))}
      </div>
      <Timeline key={shown} name={name} session={shown} />
    </section>
  )
}

function Timeline({ name, session }: { name: string; session: string }) {
  const [problemsOnly, setProblemsOnly] = useState(false)
  const [selected, setSelected] = useState<number[]>([])
  const action = useAction(name)
  const events = useQuery({
    queryKey: keys.part(name, `session:${session}`),
    queryFn: () => api.get<{ events: SessionEvent[] }>(projectPath(name, `/sessions/${session}`)),
    refetchInterval: 3000,
  })
  const items = (events.data?.events ?? []).filter((e) => !problemsOnly || e.problem)
  const toggle = (n: number) =>
    setSelected((current) => (current.includes(n) ? current.filter((x) => x !== n) : [...current, n]))
  const ref = reference(session, selected)

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-1.5 text-xs">
          <input type="checkbox" checked={problemsOnly} onChange={(e) => setProblemsOnly(e.target.checked)} />
          Only problems
        </label>
        <span className="text-xs text-muted-foreground">
          {selected.length
            ? `${selected.length} step(s) selected: ${ref}`
            : 'Select the steps that matter (or none for all).'}
        </span>
        <div className="ml-auto flex flex-wrap gap-2">
          <Button
            size="sm"
            onClick={() => draftInChat(`Bug: ${ref} — `, 'what went wrong, and what you expected')}
            title="Puts the reference into the chat; describe what you expected, then send"
          >
            <Bug /> Report a bug
          </Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => draftInChat(`Change request (${ref}): `, 'what should change')}
          >
            <MessageSquarePlus /> Ask for a change
          </Button>
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={`Delete session ${session}`}
            onClick={() => action.mutate({ method: 'delete', path: `/sessions/${session}` })}
          >
            <Trash2 />
          </Button>
        </div>
      </div>
      <ol
        aria-label={`Steps of ${session}`}
        className="max-h-96 space-y-0.5 overflow-y-auto rounded-xl bg-background p-2 font-mono text-xs"
      >
        {items.length === 0 && (
          <li className="p-2 text-muted-foreground">Nothing recorded yet: use the software above.</li>
        )}
        {items.map((event, index) =>
          event.n !== undefined ? (
            <li key={`${event.n}`}>
              <label
                className={cn(
                  'flex cursor-pointer items-start gap-2 rounded-md px-2 py-1 hover:bg-accent',
                  event.problem && 'text-destructive',
                  selected.includes(event.n) && 'bg-accent',
                )}
              >
                <input
                  type="checkbox"
                  checked={selected.includes(event.n)}
                  onChange={() => toggle(event.n!)}
                  aria-label={`#${event.n} ${event.text}`}
                  className="mt-0.5"
                />
                <span className="w-8 shrink-0 text-right text-muted-foreground">#{event.n}</span>
                <span className="break-all">{event.text}</span>
              </label>
            </li>
          ) : (
            <li
              key={`log-${index}`}
              className={cn('pl-12 text-muted-foreground', event.problem && 'text-destructive/80')}
            >
              {event.service}: {event.line}
            </li>
          ),
        )}
      </ol>
    </div>
  )
}
