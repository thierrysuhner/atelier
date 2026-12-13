import { useQuery } from '@tanstack/react-query'
import { Check, FastForward, History, Play, RotateCcw, Wrench } from 'lucide-react'
import { useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { Link } from 'react-router'
import remarkGfm from 'remark-gfm'

import { TicketBoard } from '@/components/output/TicketBoard'
import { WholeChangeReview } from '@/components/output/WholeChangeReview'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { api, projectPath } from '@/lib/api'
import { keys, useAction, useFile, useJob } from '@/lib/queries'
import { cn } from '@/lib/utils'

interface Step {
  artefact: string
  label: string
  agent: string
  action: 'update' | 'keep'
  instruction: string
  affects: string[]
  status: string
  reply: string
}

interface Change {
  id: string
  summary: string
  kind: string
  request: string
  status: string
  progress: string
  interrupted: boolean
  plan_text?: string
  steps: Step[]
  /** Step 41: the whole change prepared at once, waiting on the review page. */
  whole?: {
    status: 'preparing' | 'ready' | 'stopped'
    stopped: { step: number | null; reason: string } | null
  } | null
  can_prepare?: boolean
  next: {
    kind: string
    text: string
    step?: number | null
    artefact?: string | null
    agent?: string | null
    waiting_fix?: boolean
    step_status?: string | null
  }
}

interface Drift {
  active: boolean
  drift: boolean
  note: string | null
  hand_edits: Record<string, string[]>
  accepted: number
  items: {
    key: string
    message: string
    diagrams: string[]
    trace: string[]
    tests: number
    directions: { direction: string; label: string; help: string; blocked: string | null }[]
  }[]
  notes: string[]
}

const STEP_ICONS: Record<string, string> = {
  pending: '○',
  running: '⏳',
  proposed: '📝',
  no_change: '➖',
  skipped: '⏭',
  failed: '❌',
  done: '✅',
}

/**
 * P7: a change request, bug report, or new requirement carried through every artefact (the
 * change plan), the tickets waiting for one (step 63), drift between design, code, and deployment, and the project's history.
 */
export function MaintenanceView({ name }: { name: string }) {
  const change = useQuery({
    queryKey: keys.part(name, 'change'),
    queryFn: () => api.get<Change | null>(projectPath(name, '/change')),
  })
  return (
    <div className="space-y-4">
      {change.data?.whole ? (
        <WholeChangeReview name={name} />
      ) : change.data ? (
        <ChangePlan key={`${change.data.id}-${change.data.status}`} name={name} change={change.data} />
      ) : (
        <p className="rounded-2xl bg-card p-5 text-sm text-muted-foreground">
          No change in progress. Start a ticket below, or describe a change request, a bug, or a new
          requirement in the chat: the Consistency Keeper plans how it goes through requirements, design,
          code, tests, and deployment.
        </p>
      )}
      <TicketBoard name={name} />
      <DriftPanel name={name} />
      <HistoryPanel name={name} />
      <Changelog name={name} />
    </div>
  )
}

function ChangePlan({ name, change }: { name: string; change: Change }) {
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const [steps, setSteps] = useState(
    change.steps.map((s) => ({ action: s.action, instruction: s.instruction })),
  )
  const [note, setNote] = useState('')
  const next = change.next
  const post = (path: string, body?: unknown) => action.mutate({ path: `/change/${path}`, body })

  return (
    <section aria-label="Change plan" className="space-y-4 rounded-2xl bg-card p-5">
      <header>
        <div className="text-xs text-muted-foreground">
          {change.kind}: “{change.request}”
        </div>
        <h2 className="text-lg">
          Change {change.id}: {change.summary}
        </h2>
        <p className="text-sm text-muted-foreground">{change.progress}</p>
      </header>
      {change.interrupted && (
        <p className="text-sm text-warning">
          A step was interrupted (the environment stopped while it ran). Run it again.
        </p>
      )}
      {change.status === 'planned' ? (
        <div className="space-y-3">
          <p className="text-sm">Plan: {change.plan_text}</p>
          {change.steps.map((step, index) => (
            <div key={step.artefact} className="space-y-2 rounded-xl bg-background p-3">
              <div className="flex flex-wrap items-center gap-3 text-sm">
                <span className="font-medium">
                  {index + 1}. {step.label} | {step.agent}
                </span>
                {(['update', 'keep'] as const).map((value) => (
                  <label key={value} className="flex items-center gap-1.5 text-xs">
                    <input
                      type="radio"
                      name={`step-${index}`}
                      checked={steps[index]?.action === value}
                      onChange={() =>
                        setSteps((s) => s.map((x, i) => (i === index ? { ...x, action: value } : x)))
                      }
                    />
                    {value === 'update' ? 'update it' : 'keep it, approve again'}
                  </label>
                ))}
              </div>
              <Textarea
                aria-label={`Instruction for step ${index + 1}`}
                value={steps[index]?.instruction ?? ''}
                onChange={(e) =>
                  setSteps((s) => s.map((x, i) => (i === index ? { ...x, instruction: e.target.value } : x)))
                }
                rows={2}
                className="bg-card text-sm"
              />
              {step.affects.length > 0 && (
                <p className="text-xs text-muted-foreground">Affects: {step.affects.join(', ')}</p>
              )}
            </div>
          ))}
          <div className="flex flex-wrap items-center gap-2">
            {change.can_prepare && (
              <Button disabled={running} onClick={() => post('prepare', { steps })}>
                <FastForward /> Prepare the whole change
              </Button>
            )}
            <Button
              variant={change.can_prepare ? 'secondary' : 'default'}
              disabled={running}
              onClick={() => post('approve-plan', { steps })}
            >
              <Check /> Approve the plan, go step by step
            </Button>
            <Button variant="ghost" disabled={running} onClick={() => post('end')}>
              Discard the plan
            </Button>
          </div>
        </div>
      ) : (
        <>
          <ol className="space-y-2">
            {change.steps.map((step, index) => (
              <li
                key={step.artefact}
                className={cn(
                  'rounded-xl bg-background p-3 text-sm',
                  next.step === index && 'ring-1 ring-brand',
                )}
              >
                <div>
                  <span aria-label={step.status}>{STEP_ICONS[step.status] ?? '○'}</span>{' '}
                  <span className="font-medium">
                    {index + 1}. {step.label}
                  </span>{' '}
                  <span className="text-muted-foreground">
                    ({step.action === 'update' ? 'update' : 'keep, approve again'})
                  </span>
                </div>
                <p className="mt-1 text-muted-foreground">{step.instruction}</p>
                {step.reply && ['no_change', 'failed', 'proposed'].includes(step.status) && (
                  <details className="mt-1">
                    <summary className="cursor-pointer text-xs">{step.agent}’s answer</summary>
                    <div className="prose-chat mt-1 text-xs">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>{step.reply}</ReactMarkdown>
                    </div>
                  </details>
                )}
              </li>
            ))}
          </ol>
          <div className="space-y-3 rounded-xl bg-background p-4">
            <p className="text-sm">
              <span className="font-medium">Next:</span> {next.text}
            </p>
            <div className="flex flex-wrap items-center gap-2">
              {next.kind === 'run' && (
                <Button size="sm" disabled={running} onClick={() => post('run-step')}>
                  <Play /> Run this step
                </Button>
              )}
              {next.kind === 'run' && change.can_prepare && (
                <Button size="sm" variant="secondary" disabled={running} onClick={() => post('prepare')}>
                  <FastForward /> Prepare the rest at once
                </Button>
              )}
              {next.kind === 'approve' && (
                <Button size="sm" disabled={running} onClick={() => post('approve')}>
                  <Check /> Approve {next.artefact}
                </Button>
              )}
              {next.kind === 'run_tests' && (
                <Button size="sm" disabled={running} onClick={() => post('run-tests')}>
                  <Play /> Run the tests
                </Button>
              )}
              {next.kind === 'run_smoke' && (
                <Button size="sm" disabled={running} onClick={() => post('run-smoke')}>
                  <Play /> Run the smoke test
                </Button>
              )}
              {next.kind === 'run_system_tests' && (
                <Button size="sm" disabled={running} onClick={() => post('run-system-tests')}>
                  <Play /> Run the system tests
                </Button>
              )}
              {next.kind === 'fix_system_tests' && !next.waiting_fix && (
                <Button size="sm" disabled={running} onClick={() => post('fix-system-tests')}>
                  <Wrench /> Let the Test Engineer fix them
                </Button>
              )}
              {next.kind === 'fix_system_tests' && next.waiting_fix && (
                <Link className="text-xs font-medium underline" to={`/projects/${name}/tests`}>
                  Open P5 Tests
                </Link>
              )}
              {next.kind === 'write_system_tests' && (
                <Button size="sm" disabled={running} onClick={() => post('write-system-tests')}>
                  <Wrench /> Let the Test Engineer write them
                </Button>
              )}
              {['run_system_tests', 'fix_system_tests', 'write_system_tests'].includes(next.kind) && (
                <Link
                  className="text-xs text-muted-foreground underline"
                  to={`/projects/${name}/deployment#system-tests`}
                >
                  See the system tests
                </Link>
              )}
              {next.kind === 'finish' && (
                <Button size="sm" disabled={running} onClick={() => post('finish')}>
                  <Check /> Finish the change
                </Button>
              )}
              {next.kind === 'adjust' && (
                <Button size="sm" disabled={running} onClick={() => post('adjust')}>
                  <Wrench /> Let the {next.agent} fix it
                </Button>
              )}
              {next.kind === 'bug_fix' &&
                (next.waiting_fix ? (
                  <span className="text-xs text-muted-foreground">
                    A proposed fix is waiting in P5 Tests: accept or discard it there.
                  </span>
                ) : (
                  <Button size="sm" disabled={running} onClick={() => post('bug-fix')}>
                    <Wrench /> Let the Bug Fixer fix it
                  </Button>
                ))}
              {next.kind === 'design_first' && (
                <Button size="sm" disabled={running} onClick={() => post('design-first')}>
                  Change the design first
                </Button>
              )}
            </div>
            {(['decide', 'stopped', 'rerun_test'].includes(next.kind) ||
              (next.kind === 'design_first' && next.step_status === 'no_change')) &&
              next.step !== null &&
              next.step !== undefined && (
                <div className="space-y-2">
                  <Textarea
                    aria-label="Note for the agent"
                    placeholder="Note for the agent (optional), e.g. an answer to its question"
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    rows={2}
                    className="bg-card text-sm"
                  />
                  <div className="flex gap-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={running}
                      onClick={() => post('retry', { note })}
                    >
                      <RotateCcw /> Run this step again
                    </Button>
                    {['decide', 'design_first'].includes(next.kind) && (
                      <Button size="sm" variant="ghost" disabled={running} onClick={() => post('skip')}>
                        Go on without it
                      </Button>
                    )}
                  </div>
                </div>
              )}
          </div>
          {next.kind !== 'finish' && (
            <Button variant="ghost" size="sm" disabled={running} onClick={() => post('end')}>
              End the change
            </Button>
          )}
        </>
      )}
    </section>
  )
}

function DriftPanel({ name }: { name: string }) {
  const drift = useQuery({
    queryKey: keys.part(name, 'drift'),
    queryFn: () => api.get<Drift>(projectPath(name, '/drift')),
  })
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const data = drift.data
  if (!data) return null
  const fix = (direction: string, keys?: string[]) =>
    action.mutate({ path: '/drift/fix', body: { direction, keys: keys ?? null } })
  if (!data.drift) {
    return (
      <p className="chip-glass">
        {data.active
          ? 'Design, code, and deployment match'
          : (data.note ?? 'Consistency is checked once the code is approved.')}
      </p>
    )
  }
  const groups = ['design', 'code', 'deployment']
    .map((direction) => ({
      direction,
      items: data.items.filter((i) => i.directions.some((d) => d.direction === direction)),
    }))
    .filter((g) => g.items.length > 1)
  return (
    <section aria-label="Drift" className="space-y-3 rounded-2xl bg-card p-5">
      <h2 className="font-medium">
        Drift: {data.items.length} difference(s) between design, code, and deployment
      </h2>
      <p className="text-sm text-muted-foreground">
        For each difference, choose which side is right: the other side is changed to match, and you accept or
        discard the change in its phase.
      </p>
      {Object.keys(data.hand_edits).length > 0 && (
        <p className="text-sm">
          Edited by hand since the last approval:{' '}
          {Object.entries(data.hand_edits)
            .map(([artefact, files]) => `${files.join(', ')} (${artefact})`)
            .join('; ')}
        </p>
      )}
      {data.notes.map((note) => (
        <p key={note} className="text-sm text-warning">
          {note}
        </p>
      ))}
      {data.items.map((item) => (
        <div key={item.key} className="space-y-2 rounded-xl bg-background p-3">
          <p className="text-sm font-medium">{item.message}</p>
          <p className="text-xs text-muted-foreground">
            {[
              item.diagrams.length ? `shown in the ${item.diagrams.join(', ')}` : '',
              item.trace.length ? `comes from ${item.trace.join(', ')}` : '',
              item.tests ? `${item.tests} test(s) run again after the fix` : '',
            ]
              .filter(Boolean)
              .join('; ')}
          </p>
          <div className="flex flex-wrap gap-2">
            {item.directions.length === 0 && (
              <span className="text-xs text-muted-foreground">Fix the syntax error first.</span>
            )}
            {item.directions.map((d) => (
              <Button
                key={d.direction}
                size="sm"
                variant="secondary"
                title={d.blocked ?? d.help}
                disabled={running || Boolean(d.blocked)}
                onClick={() => fix(d.direction, [item.key])}
              >
                {d.label}
              </Button>
            ))}
          </div>
        </div>
      ))}
      {groups.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-medium">All at once</span>
          {groups.map((group) => {
            const blocked = group.items[0].directions.find((d) => d.direction === group.direction)?.blocked
            return (
              <Button
                key={group.direction}
                size="sm"
                disabled={running || Boolean(blocked)}
                title={blocked ?? undefined}
                onClick={() => fix(group.direction)}
              >
                {group.items[0].directions.find((d) => d.direction === group.direction)?.label} (
                {group.items.length})
              </Button>
            )
          })}
        </div>
      )}
      {data.accepted > 0 && (
        <p className="text-xs text-muted-foreground">
          {data.accepted} difference(s) you accepted in the code aren’t listed.
        </p>
      )}
      {data.note && <p className="text-sm text-warning">{data.note}</p>}
    </section>
  )
}

function HistoryPanel({ name }: { name: string }) {
  const history = useQuery({
    queryKey: keys.part(name, 'history'),
    queryFn: () =>
      api.get<{ commit: string; message: string; date: string; tags: string[] }[]>(
        projectPath(name, '/history'),
      ),
  })
  const action = useAction(name)
  const job = useJob(name)
  const [chosen, setChosen] = useState('')
  const [sure, setSure] = useState(false)
  const entries = history.data ?? []
  return (
    <details className="rounded-2xl bg-card p-5">
      <summary className="flex cursor-pointer items-center gap-2 text-sm">
        <History className="size-4" /> History ({entries.length} versions)
      </summary>
      <ul className="mt-3 space-y-1 text-xs">
        {entries.slice(0, 15).map((entry) => (
          <li key={entry.commit} className="flex gap-2">
            <span className="tabular-nums text-muted-foreground">
              {entry.date.slice(0, 16).replace('T', ' ')}
            </span>
            <span>{entry.message}</span>
            {entry.tags.map((tag) => (
              <span key={tag} className="chip-glass">
                {tag}
              </span>
            ))}
          </li>
        ))}
      </ul>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <select
          aria-label="Version to go back to"
          value={chosen}
          onChange={(e) => setChosen(e.target.value)}
          className="h-9 max-w-md rounded-full border bg-background px-3 text-xs"
        >
          <option value="">Choose a version to go back to</option>
          {entries.slice(1).map((entry) => (
            <option key={entry.commit} value={entry.commit}>
              {entry.commit.slice(0, 7)} {entry.message.slice(0, 60)}
            </option>
          ))}
        </select>
        <label className="flex items-center gap-1.5 text-xs">
          <input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} />
          Restore it (a new version; what changed must be approved again)
        </label>
        <Button
          size="sm"
          variant="secondary"
          disabled={!chosen || !sure || job.data?.status === 'running'}
          onClick={() =>
            action.mutate(
              { path: '/history/restore', body: { commit: chosen } },
              { onSuccess: () => setSure(false) },
            )
          }
        >
          Restore this version
        </Button>
      </div>
    </details>
  )
}

function Changelog({ name }: { name: string }) {
  const history = useQuery({
    queryKey: keys.part(name, 'history'),
    queryFn: () => api.get<{ commit: string }[]>(projectPath(name, '/history')),
  })
  const file = useFile(name, history.data ? 'CHANGELOG.md' : undefined, true)
  if (!file.data?.text) return null
  return (
    <details className="rounded-2xl bg-card p-5">
      <summary className="cursor-pointer text-sm">Change log</summary>
      <article className="prose-doc mt-3 text-sm">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{file.data.text}</ReactMarkdown>
      </article>
    </details>
  )
}
