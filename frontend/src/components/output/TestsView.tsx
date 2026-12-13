import { useQuery } from '@tanstack/react-query'
import { Bug, Check, Lightbulb, MessageSquare, Play, Sparkles, Undo2, Wrench } from 'lucide-react'
import { useState } from 'react'

import { ArtefactFiles } from '@/components/artefact/ArtefactFiles'
import { Proposals, type Weakened, WeakenedTests } from '@/components/artefact/Proposals'
import { MutationTests, type MutationState } from '@/components/output/MutationTests'
import { SystemTests, TestName, Verifies } from '@/components/output/SystemTests'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api, projectPath } from '@/lib/api'
import { keys, useAction, useJob } from '@/lib/queries'
import { useSelection } from '@/lib/selection'
import { cn } from '@/lib/utils'

interface TestRow {
  id: string
  name: string
  file: string | null
  status: 'passed' | 'failed' | 'error' | 'skipped'
  caught_bug: boolean
  verifies: string[]
  seconds: number
  message: string | null
  level: 'unit' | 'scenario' | 'property'
  counterexample: string | null
}

interface TaskProposal {
  id: string
  label: string
  kind: 'fix' | 'bug'
  diff: string
  test?: string
  cause?: string
  changes_test?: boolean
  explanation?: string
  weakened?: Weakened | null
  criterion?: string
  description?: string
}

interface TestsState {
  has_tests: boolean
  can_write: boolean
  blocked: string | null
  run?: {
    current: boolean
    ok: boolean
    failing: boolean
    summary: string
    groups: { id: string; title: string; tests: TestRow[] }[]
    failures: { key: string; name: string; message: string; counterexample: string | null }[]
  } | null
  injected_bug?: { description: string; criterion: string } | null
  can_inject?: boolean
  fix_refusal?: string | null
  accept?: { failures: string[]; gaps: string[] } | null
  accepted?: { tests: string[]; reason: string; gaps: { gap: string; element: string; reason: string }[] }
  warnings?: string[]
  proposals?: TaskProposal[]
  mutation?: MutationState
}

const STATUS: Record<TestRow['status'], string> = {
  passed: 'text-success',
  failed: 'text-destructive',
  error: 'text-destructive',
  skipped: 'text-muted-foreground',
}

const LEVELS: Record<TestRow['level'], string> = {
  unit: 'Calls the classes directly',
  scenario: "Goes through the web framework's test client, like a scenario",
  property: 'Checks a rule of the design on many generated inputs (property-based)',
}

/** P5: run the tests, results by use case, explain and fix failures, the injected-bug demo (C7). */
export function TestsView({ name }: { name: string }) {
  const state = useQuery({
    queryKey: keys.part(name, 'tests'),
    queryFn: () => api.get<TestsState | null>(projectPath(name, '/tests')),
  })
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const data = state.data
  if (data === null)
    return <p className="rounded-2xl bg-card p-6 text-sm text-muted-foreground">There is no design yet.</p>
  if (!data) return null
  if (!data.has_tests) {
    return (
      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-4 rounded-2xl bg-card p-6">
          <p className="text-sm text-muted-foreground">
            {data.blocked ?? 'The Test Engineer writes tests from the requirements and the design.'}
          </p>
          {data.can_write && (
            <Button disabled={running} onClick={() => action.mutate({ path: '/tests/write' })}>
              <Sparkles /> Write the tests
            </Button>
          )}
        </div>
        <ArtefactFiles name={name} artefact="tests" />
      </div>
    )
  }
  const run = data.run
  return (
    <div className="space-y-4">
      {data.proposals?.map((proposal) => (
        <TaskCard key={proposal.id} name={name} task={proposal} running={running} />
      ))}
      <Proposals name={name} artefact="tests" />
      <div className="flex flex-wrap items-center gap-2">
        <Button disabled={running} onClick={() => action.mutate({ path: '/tests/run' })}>
          <Play /> Run tests
        </Button>
        {data.injected_bug ? (
          <Button
            variant="secondary"
            disabled={running}
            onClick={() => action.mutate({ path: '/tests/undo-bug' })}
          >
            <Undo2 /> Undo bug
          </Button>
        ) : (
          <Button
            variant="secondary"
            disabled={running || !data.can_inject}
            title={data.fix_refusal ?? 'Shows that the tests catch bugs. It needs all tests to pass first.'}
            onClick={() => action.mutate({ path: '/tests/inject-bug' })}
          >
            <Bug /> Inject bug
          </Button>
        )}
      </div>
      {data.injected_bug && (
        <p className="rounded-2xl bg-card p-4 text-sm">
          Injected bug: {data.injected_bug.description} It breaks {data.injected_bug.criterion}. Undo it, or
          let the Bug Fixer repair it.
        </p>
      )}
      {run ? (
        <Results name={name} run={run} running={running} refusal={data.fix_refusal ?? null} />
      ) : (
        <p className="text-sm text-muted-foreground">The tests haven’t run yet.</p>
      )}
      {data.accept && (data.accept.failures.length > 0 || data.accept.gaps.length > 0) && (
        <AcceptForm
          name={name}
          failures={data.accept.failures.length}
          gaps={data.accept.gaps.length}
          running={running}
        />
      )}
      <Accepted name={name} accepted={data.accepted} running={running} />
      {data.mutation && <MutationTests name={name} state={data.mutation} running={running} />}
      <SystemTests name={name} compact />
      {data.warnings && data.warnings.length > 0 && (
        <ul className="space-y-1 rounded-2xl bg-card p-5 text-sm text-warning">
          {data.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}
      <ArtefactFiles name={name} artefact="tests" />
    </div>
  )
}

function Results({
  name,
  run,
  running,
  refusal,
}: {
  name: string
  run: NonNullable<TestsState['run']>
  running: boolean
  refusal: string | null
}) {
  const { element, setElement } = useSelection()
  const action = useAction(name)
  const [chosen, setChosen] = useState<string | null>(null)
  const failure = run.failures.find((f) => f.key === chosen) ?? run.failures[0]
  return (
    <section aria-label="Test results" className="space-y-4 rounded-2xl bg-card p-5">
      {!run.current && (
        <p className="text-sm text-warning">
          The code or the tests changed since this run. Run the tests again.
        </p>
      )}
      <p
        className={cn(
          'text-sm font-medium',
          run.ok ? 'text-success' : run.failing ? 'text-destructive' : 'text-warning',
        )}
      >
        Last run: {run.summary}
      </p>
      {run.groups.map((group) => (
        <div key={group.id} className="space-y-1">
          <h3 className="text-sm font-medium">{group.title}</h3>
          <table className="w-full text-sm">
            <tbody>
              {group.tests.map((test) => (
                <tr key={test.id} className="border-b last:border-0">
                  <td className={cn('w-28 py-1.5 text-xs', STATUS[test.status])}>
                    {test.caught_bug ? '🐞 caught the bug' : test.status}
                  </td>
                  <td className="py-1.5">
                    <TestName name={test.name} />
                    <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
                      <span className="chip-glass text-[11px]" title={LEVELS[test.level]}>
                        {test.level}
                      </span>
                      <Verifies ids={test.verifies} />
                    </div>
                    {test.counterexample && test.status !== 'passed' && (
                      <p className="mt-1 text-xs text-destructive">
                        Smallest failing input: <code className="font-mono">{test.counterexample}</code>
                      </p>
                    )}
                  </td>
                  <td className="w-16 py-1.5 text-right text-xs tabular-nums text-muted-foreground">
                    {test.seconds}s
                  </td>
                  <td className="w-10 py-1.5 text-right">
                    <Button
                      size="icon-xs"
                      variant={element === test.id ? 'brand' : 'ghost'}
                      aria-label={`Ask about ${test.name}`}
                      onClick={() => setElement(element === test.id ? null : test.id)}
                    >
                      <MessageSquare />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      {run.current && run.failures.length > 0 && failure && (
        <div className="space-y-2 rounded-xl bg-background p-4">
          <h3 className="text-sm font-medium">Failing tests</h3>
          <select
            aria-label="Failing test"
            value={failure.key}
            onChange={(e) => setChosen(e.target.value)}
            className="h-9 max-w-full rounded-full border bg-card px-3 text-sm"
          >
            {run.failures.map((f) => (
              <option key={f.key} value={f.key}>
                {f.name}
              </option>
            ))}
          </select>
          {failure.counterexample && (
            <p className="text-sm">
              Smallest failing input (found by shrinking):{' '}
              <code className="font-mono text-destructive">{failure.counterexample}</code>
            </p>
          )}
          {failure.message && (
            <pre className="max-h-64 overflow-auto font-mono text-xs">{failure.message}</pre>
          )}
          {refusal ? (
            <p className="text-xs text-muted-foreground">{refusal}</p>
          ) : (
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                disabled={running}
                onClick={() => action.mutate({ path: '/tests/explain', body: { test: failure.key } })}
              >
                <Lightbulb /> Explain & propose fix
              </Button>
              {run.failures.length > 1 && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={running}
                  title="One test after the other; each fix that passes the run is applied as its own commit"
                  onClick={() => action.mutate({ path: '/tests/fix-all' })}
                >
                  <Wrench /> Fix all {run.failures.length} failing tests
                </Button>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  )
}

function TaskCard({ name, task, running }: { name: string; task: TaskProposal; running: boolean }) {
  const action = useAction(name)
  return (
    <article className="space-y-3 rounded-2xl bg-card p-5">
      {task.kind === 'fix' ? (
        <>
          <h3 className="font-medium">
            Proposed fix for {task.test} ({task.cause})
          </h3>
          <p className="text-sm">{task.explanation}</p>
          {task.changes_test && (
            <p className="text-sm text-warning">
              This changes the test. Check that it still verifies the requirement.
            </p>
          )}
          {task.weakened && <WeakenedTests weakened={task.weakened} />}
        </>
      ) : (
        <>
          <h3 className="font-medium">Proposed bug (breaks {task.criterion})</h3>
          <p className="text-sm">{task.description}</p>
        </>
      )}
      <pre className="max-h-80 overflow-auto rounded-xl bg-background p-3 font-mono text-xs">
        {task.diff.split('\n').map((line, index) => (
          <div
            key={index}
            className={
              line.startsWith('+') ? 'text-success' : line.startsWith('-') ? 'text-destructive' : undefined
            }
          >
            {line || ' '}
          </div>
        ))}
      </pre>
      <div className="flex gap-2">
        <Button
          size="sm"
          disabled={running}
          onClick={() => action.mutate({ path: `/tests/proposals/${task.id}/accept` })}
        >
          <Check />{' '}
          {task.kind !== 'fix'
            ? 'Accept: inject this bug'
            : task.weakened
              ? 'Accept the fix anyway'
              : 'Accept the fix'}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={running}
          onClick={() => action.mutate({ path: `/proposals/${task.id}/discard` })}
        >
          Discard
        </Button>
      </div>
    </article>
  )
}

function AcceptForm({
  name,
  failures,
  gaps,
  running,
}: {
  name: string
  failures: number
  gaps: number
  running: boolean
}) {
  const action = useAction(name)
  const [reason, setReason] = useState('')
  const parts = [failures ? `${failures} failure(s)` : '', gaps ? `${gaps} coverage gap(s)` : ''].filter(
    Boolean,
  )
  return (
    <form
      className="flex flex-wrap items-center gap-2 rounded-2xl bg-card p-4"
      onSubmit={(e) => {
        e.preventDefault()
        action.mutate({ path: '/tests/accept', body: { reason } }, { onSuccess: () => setReason('') })
      }}
    >
      <Input
        aria-label="Why is this acceptable?"
        placeholder="Why is this acceptable? (required)"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        className="h-9 max-w-md bg-background"
      />
      <Button size="sm" type="submit" variant="secondary" disabled={running || !reason.trim()}>
        Accept {parts.join(' and ')}
      </Button>
    </form>
  )
}

function Accepted({
  name,
  accepted,
  running,
}: {
  name: string
  accepted: TestsState['accepted']
  running: boolean
}) {
  const action = useAction(name)
  if (!accepted || (!accepted.tests.length && !accepted.gaps.length)) return null
  return (
    <div className="space-y-1.5 rounded-2xl bg-card p-4 text-sm">
      {accepted.tests.length > 0 && <p>You accepted the failing tests: {accepted.reason}</p>}
      {accepted.gaps.map((gap) => (
        <div key={gap.element} className="flex flex-wrap items-center gap-2 text-muted-foreground">
          <span>
            Accepted: {gap.gap} ({gap.reason})
          </span>
          <Button
            size="xs"
            variant="ghost"
            disabled={running}
            onClick={() =>
              action.mutate({
                method: 'delete',
                path: `/tests/accepted-gaps/${encodeURIComponent(gap.element)}`,
              })
            }
          >
            Take back
          </Button>
        </div>
      ))}
    </div>
  )
}
