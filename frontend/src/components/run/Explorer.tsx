import { useQuery } from '@tanstack/react-query'
import { Bug, ScanSearch, Swords } from 'lucide-react'

import { AgentOrb } from '@/components/AgentOrb'
import { Button } from '@/components/ui/button'
import { api, projectPath } from '@/lib/api'
import { draftInChat } from '@/lib/chat-draft'
import { keys, useAction, useJob } from '@/lib/queries'

export interface ExplorerFinding {
  id: string
  kind: 'server-error' | 'page-error' | 'console-error' | 'request-failed' | 'unknown-option' | 'criterion'
  title: string
  use_case: string
  criterion: string | null
  expected: string | null
  actual: string | null
  steps: string[]
  reference: string | null
  bug_report: string
}

export interface Exploration {
  time: string
  session: string | null
  use_cases: string[]
  steps: number
  findings: ExplorerFinding[]
  note: string | null
}

interface ExplorerState {
  can_run: boolean
  exploration: Exploration | null
  explore_refusal: string | null
}

const KIND: Record<ExplorerFinding['kind'], string> = {
  'server-error': 'Server error',
  'page-error': 'Error in the page',
  'console-error': 'Console error',
  'request-failed': 'Request failed',
  'unknown-option': 'Takes an unknown option',
  criterion: 'Contradicts a criterion',
}

/**
 * Step 39: the Explorer tries to break the running app through its pages and over HTTP,
 * in a recorded session of its own. Each finding points at its recorded steps; *Report a
 * bug* puts them into the chat (unsent, R1), and the change plan's failing test repeats them.
 */
export function Explorer({ name }: { name: string }) {
  const state = useQuery({
    queryKey: keys.part(name, 'run'),
    queryFn: () => api.get<ExplorerState>(projectPath(name, '/run')),
  })
  const job = useJob(name)
  const action = useAction(name)
  const data = state.data
  if (!data || !data.can_run) return null
  const exploring = job.data?.status === 'running' && job.data.label === 'Exploring the running app'
  const busy = job.data?.status === 'running'
  const last = data.exploration

  return (
    <section aria-label="Explorer" className="space-y-4 rounded-2xl bg-card p-5">
      <header className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="flex items-center gap-2 font-medium">
            <Swords className="size-4" /> Try to break it
          </h2>
          <p className="text-xs text-muted-foreground">
            The Explorer uses the running app in a browser and over HTTP, one use case at a time: empty and
            too long inputs, values outside the limits, unknown options, the same form twice. Our code finds
            server errors, errors in the page and unknown options that are taken; the Explorer reports what
            contradicts an acceptance criterion. What it does is recorded as a session of its own.
          </p>
        </div>
        <Button
          size="sm"
          disabled={busy || Boolean(data.explore_refusal)}
          title={data.explore_refusal ?? undefined}
          onClick={() => action.mutate({ path: '/run/explore' })}
        >
          <ScanSearch /> {last ? 'Explore again' : 'Explore'}
        </Button>
      </header>
      {data.explore_refusal && !exploring && (
        <p className="text-xs text-muted-foreground">{data.explore_refusal}</p>
      )}
      {exploring && (
        <p className="flex items-center gap-2 text-sm">
          <AgentOrb state="searching" size={20} /> {job.data?.progress || 'Exploring …'}
        </p>
      )}
      {last && !exploring && <Findings exploration={last} />}
    </section>
  )
}

function Findings({ exploration }: { exploration: Exploration }) {
  const where = exploration.session ? ` in ${exploration.session} (${exploration.steps} steps)` : ''
  return (
    <div className="space-y-3">
      <p className="text-sm">
        Tried {exploration.use_cases.join(', ') || 'nothing'}
        {where}:{' '}
        {exploration.findings.length ? `${exploration.findings.length} finding(s).` : 'nothing broke.'}
      </p>
      {exploration.note && <p className="text-sm text-destructive">{exploration.note}</p>}
      <ul aria-label="Findings" className="space-y-2">
        {exploration.findings.map((finding) => (
          <li key={finding.id} className="space-y-1.5 rounded-xl bg-background p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="chip-glass text-xs">{finding.id}</span>
              <span className="text-xs text-muted-foreground">
                {KIND[finding.kind] ?? finding.kind} | {finding.use_case}
                {finding.reference && ` | ${finding.reference}`}
              </span>
              <Button
                size="xs"
                className="ml-auto"
                onClick={() => draftInChat(finding.bug_report)}
                title="Puts the bug report with its recorded steps into the chat; check it, then send"
              >
                <Bug /> Report a bug
              </Button>
            </div>
            <p className="font-medium text-destructive">{finding.title}</p>
            {finding.criterion && (
              <p className="text-xs">
                <span className="font-medium">{finding.criterion}</span> expects {finding.expected}; instead{' '}
                {finding.actual}
              </p>
            )}
            {finding.steps.length > 0 && (
              <details>
                <summary className="cursor-pointer text-xs text-muted-foreground">
                  The Explorer's steps ({finding.steps.length})
                </summary>
                <ol className="mt-1 list-decimal space-y-0.5 pl-6 font-mono text-xs">
                  {finding.steps.map((step, index) => (
                    <li key={index} className="break-all">
                      {step}
                    </li>
                  ))}
                </ol>
              </details>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
