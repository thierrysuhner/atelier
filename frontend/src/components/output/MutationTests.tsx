import { Bug, FlaskConical, Sparkles } from 'lucide-react'
import type { ReactNode } from 'react'

import { Verifies } from '@/components/output/SystemTests'
import { Button } from '@/components/ui/button'
import { useAction } from '@/lib/queries'
import { cn } from '@/lib/utils'

export interface Mutant {
  id: string
  file: string
  line: number
  function: string
  rule: string
  change: string
  old: string
  new: string
  criteria: string[]
  tests: number
  status: 'killed' | 'timeout' | 'survived' | 'no_tests' | 'error' | 'not_run'
}

interface Score {
  id: string
  caught: number
  total: number
  score: number | null
  survived?: string[]
}

export interface MutationState {
  available: boolean
  note: string | null
  can_run: boolean
  refusal: string | null
  run: {
    current: boolean
    time: string | null
    summary: {
      total: number
      caught: number
      survived: number
      no_tests: number
      not_run: number
      score: number | null
    }
    min_score: number
    criteria: Score[]
    requirements: Score[]
    mutants: Mutant[]
    can_write_test: boolean
    can_inject: boolean
  } | null
}

const percent = (score: number | null) => (score === null ? '–' : `${Math.round(score * 100)} %`)

/** Step 35: how many small changes to the code the tests notice, per criterion (no AI). */
export function MutationTests({
  name,
  state,
  running,
}: {
  name: string
  state: MutationState
  running: boolean
}) {
  const action = useAction(name)
  const run = state.run
  const survived = run?.mutants.filter((m) => m.status === 'survived') ?? []
  const caught = run?.mutants.filter((m) => m.status === 'killed' || m.status === 'timeout') ?? []
  const untested = run?.mutants.filter((m) => m.status === 'no_tests') ?? []
  return (
    <section aria-label="Mutation testing" className="space-y-4 rounded-2xl bg-card p-5">
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="text-sm font-medium">Mutation testing</h3>
        <Button
          size="sm"
          variant="secondary"
          disabled={running || !state.can_run}
          title={state.refusal ?? state.note ?? undefined}
          onClick={() => action.mutate({ path: '/tests/mutation/run' })}
        >
          <FlaskConical /> {run ? 'Run the mutants again' : 'Run the mutants'}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        {state.note ??
          'Changes the code in small ways, one place at a time (a boundary, an operator, a constant, a condition, a ' +
            'return value, a call), and runs the tests of each criterion on every change. Fixed rules, no AI. ' +
            'A change no test notices shows a gap in the tests. It never blocks an approval.'}
      </p>
      {run && (
        <>
          {!run.current && (
            <p className="text-sm text-warning">
              The code or the tests changed since this run. Run the mutants again.
            </p>
          )}
          {run.summary.total === 0 ? (
            <p className="text-sm text-muted-foreground">
              No mutants: no method is linked to an acceptance criterion (by its contract or an Implements:
              tag).
            </p>
          ) : (
            <p className="text-sm font-medium">
              The tests caught {run.summary.caught} of {run.summary.total} mutants (mutation score{' '}
              {percent(run.summary.score)})
              {run.summary.not_run > 0 && (
                <span className="font-normal text-muted-foreground">
                  , {run.summary.not_run} couldn’t run
                </span>
              )}
            </p>
          )}
          {run.criteria.length > 0 && (
            <table className="w-full text-sm" aria-label="Mutation score per criterion">
              <tbody>
                {run.criteria.map((entry) => (
                  <tr key={entry.id} className="border-b last:border-0">
                    <td className="w-32 py-1 font-mono text-xs whitespace-nowrap">{entry.id}</td>
                    <td className="py-1">
                      <div className="h-1.5 w-full max-w-48 overflow-hidden rounded-full bg-muted">
                        <div
                          className={cn(
                            'h-full rounded-full',
                            (entry.score ?? 0) < run.min_score ? 'bg-warning' : 'bg-success',
                          )}
                          style={{ width: `${Math.round((entry.score ?? 0) * 100)}%` }}
                        />
                      </div>
                    </td>
                    <td
                      className={cn(
                        'w-28 py-1 text-right text-xs tabular-nums',
                        (entry.score ?? 0) < run.min_score && 'text-warning',
                      )}
                    >
                      {entry.caught} / {entry.total}, {percent(entry.score)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {survived.length > 0 && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <h4 className="text-sm font-medium">Survived: no test noticed these changes</h4>
                {survived.length > 1 && (
                  <Button
                    size="xs"
                    className="ml-auto"
                    disabled={running || !run.can_write_test}
                    title={
                      state.refusal ??
                      'The Test Engineer adds tests that notice all of these changes, in one proposal.'
                    }
                    onClick={() => action.mutate({ path: '/tests/mutation/write-tests' })}
                  >
                    <Sparkles /> Write tests for all {survived.length}
                  </Button>
                )}
              </div>
              <ul className="space-y-2">
                {survived.map((mutant) => (
                  <MutantRow key={mutant.id} mutant={mutant}>
                    <Button
                      size="xs"
                      disabled={running || !run.can_write_test}
                      title={
                        state.refusal ??
                        'The Test Engineer adds a test that notices this change (a proposal).'
                      }
                      onClick={() => action.mutate({ path: `/tests/mutation/${mutant.id}/write-test` })}
                    >
                      <Sparkles /> Write a test for this
                    </Button>
                  </MutantRow>
                ))}
              </ul>
            </div>
          )}
          {untested.length > 0 && (
            <details className="text-sm">
              <summary className="cursor-pointer text-muted-foreground">
                {untested.length} in methods whose criteria have no test
              </summary>
              <ul className="mt-2 space-y-2">
                {untested.map((mutant) => (
                  <MutantRow key={mutant.id} mutant={mutant} />
                ))}
              </ul>
            </details>
          )}
          {caught.length > 0 && (
            <details className="text-sm">
              <summary className="cursor-pointer text-muted-foreground">{caught.length} caught</summary>
              <ul className="mt-2 space-y-2">
                {caught.map((mutant) => (
                  <MutantRow key={mutant.id} mutant={mutant}>
                    <Button
                      size="xs"
                      variant="ghost"
                      disabled={running || !run.can_inject}
                      title="Propose it as the injected bug, to see which tests catch it (needs all tests to pass)."
                      onClick={() => action.mutate({ path: `/tests/mutation/${mutant.id}/inject` })}
                    >
                      <Bug /> Inject
                    </Button>
                  </MutantRow>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </section>
  )
}

function MutantRow({ mutant, children }: { mutant: Mutant; children?: ReactNode }) {
  return (
    <li className="flex flex-wrap items-start justify-between gap-2 rounded-xl bg-background p-3">
      <div className="min-w-0 space-y-0.5">
        <p className="text-sm">
          <span className="font-mono text-xs text-muted-foreground">{mutant.id}</span>{' '}
          <span className="font-mono text-xs">{mutant.function}</span>{' '}
          <span className="text-xs text-muted-foreground">
            ({mutant.file}:{mutant.line})
          </span>
        </p>
        <p className="text-xs">
          <code className="font-mono text-destructive line-through">{mutant.old.slice(0, 80)}</code>
          {' → '}
          <code className="font-mono text-success">{mutant.new.slice(0, 80)}</code>{' '}
          <span className="text-muted-foreground">({mutant.change})</span>
        </p>
        <p className="text-xs text-muted-foreground">
          Criteria: <Verifies ids={mutant.criteria} />
        </p>
      </div>
      {children}
    </li>
  )
}
