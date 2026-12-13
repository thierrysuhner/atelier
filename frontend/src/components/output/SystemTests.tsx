import { useQuery } from '@tanstack/react-query'
import { MessageSquare, MousePointerClick, Play, Sparkles, Wrench } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api, projectPath } from '@/lib/api'
import { keys, useAction, useJob } from '@/lib/queries'
import { useSelection } from '@/lib/selection'
import { cn } from '@/lib/utils'

interface SystemRow {
  level?: 'system' | 'browser'
  id: string
  name: string
  file: string | null
  status: 'passed' | 'failed' | 'error' | 'skipped'
  verifies: string[]
  use_case: string
  seconds: number
  message: string | null
}

interface SystemState {
  count: number
  browser_count?: number
  can_write: boolean
  can_write_browser?: boolean
  blocked: string | null
  in_change: string | null
  waiting: string | null
  fixable: boolean
  can_run: boolean
  interface: { service: string; port: number; variable: string }[]
  written_gaps: string[]
  run: {
    current: boolean
    ok: boolean
    summary: string
    message: string | null
    time: string | null
    tests: SystemRow[]
    crashes: Record<string, string>
    log: string
  } | null
  open: { failures: string[]; gaps: string[] } | null
  accepted: { tests: string[]; gaps: { gap: string; element: string; reason: string }[]; reason: string }
  problem: string | null
  use_cases: { id: string; name: string }[]
}

const STATUS: Record<SystemRow['status'], string> = {
  passed: 'text-success',
  failed: 'text-destructive',
  error: 'text-destructive',
  skipped: 'text-muted-foreground',
}

/**
 * Step 28: system tests use the deployed software from outside (HTTP), never its code.
 * They're written from P5 on (from the routes) and run against the deployment from P6 on.
 */
export function SystemTests({ name, compact = false }: { name: string; compact?: boolean }) {
  const state = useQuery({
    queryKey: keys.part(name, 'system-tests'),
    queryFn: () => api.get<SystemState | null>(projectPath(name, '/system-tests')),
  })
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const data = state.data
  const { hash, key } = useLocation()
  const target = !compact && hash === '#system-tests' && Boolean(data)
  useEffect(() => {
    // Linked from the change plan and from "Waiting for you": the panel is far down the tab.
    if (target) document.getElementById('system-tests')?.scrollIntoView({ block: 'start' })
  }, [target, key])
  if (!data || (!data.count && !data.can_write && compact)) return null
  const run = data.run
  const names = Object.fromEntries(data.use_cases.map((u) => [u.id, u.name]))
  const groups = new Map<string, SystemRow[]>()
  for (const row of run?.tests ?? []) groups.set(row.use_case, [...(groups.get(row.use_case) ?? []), row])

  return (
    <section
      id={compact ? undefined : 'system-tests'}
      aria-label="System tests"
      className="scroll-mt-4 space-y-3 rounded-2xl bg-card p-5"
    >
      <header className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="font-medium">System tests</h2>
          <p className="text-xs text-muted-foreground">
            Each use case through the running software, from outside (HTTP), never its code.
            {data.count > 0 ? ` ${data.count} written.` : ''}
            {data.interface.length > 0 &&
              ` They reach ${data.interface.map((i) => `${i.service}:${i.port} (${i.variable})`).join(', ')}.`}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {data.fixable && (
            <Button
              size="sm"
              disabled={running}
              onClick={() => action.mutate({ path: '/system-tests/write', body: { fix: true } })}
            >
              <Wrench /> Fix failing system tests
            </Button>
          )}
          {data.can_write && (
            <Button
              size="sm"
              variant={data.count ? 'secondary' : 'default'}
              disabled={running}
              onClick={() => action.mutate({ path: '/system-tests/write', body: {} })}
            >
              <Sparkles /> {data.count ? 'Add system tests' : 'Write system tests'}
            </Button>
          )}
          {data.can_write_browser && (
            <Button
              size="sm"
              variant="secondary"
              disabled={running}
              title="The Test Engineer writes tests that use the pages in a browser (Playwright), run with the system tests"
              onClick={() => action.mutate({ path: '/system-tests/write', body: { browser: true } })}
            >
              <MousePointerClick /> {data.browser_count ? 'Add browser tests' : 'Write browser tests'}
            </Button>
          )}
          {data.count > 0 && (
            <Button
              size="sm"
              disabled={running || !data.can_run}
              title={data.can_run ? undefined : 'They run against the deployment (P6).'}
              onClick={() => action.mutate({ path: '/system-tests/run' })}
            >
              <Play /> Run system tests
            </Button>
          )}
        </div>
      </header>
      {data.waiting ? (
        <p className="rounded-lg bg-warning/10 p-3 text-sm text-warning">
          A proposed change to the system tests is waiting.{' '}
          {compact ? (
            'Accept or discard it above'
          ) : (
            <Link className="font-medium underline" to={`/projects/${name}/tests`}>
              Accept or discard it in the Tests tab
            </Link>
          )}
          , then run them again: until then, "Run system tests" runs the old ones.
        </p>
      ) : (
        (!data.count || data.in_change) &&
        data.blocked && <p className="text-sm text-muted-foreground">{data.blocked}</p>
      )}
      {data.count > 0 && !data.can_run && (
        <p className="text-sm text-muted-foreground">They run against the deployment, from P6 on.</p>
      )}
      {data.problem && <p className="text-sm text-warning">{data.problem}</p>}
      {data.written_gaps.length > 0 && <p className="text-sm text-warning">{data.written_gaps.join(' ')}</p>}
      {run && (
        <div className="space-y-3">
          {!run.current && (
            <p className="text-sm text-warning">
              The code, the tests, or the deployment changed since this run. Run them again.
            </p>
          )}
          <p className={cn('text-sm font-medium', run.ok ? 'text-success' : 'text-destructive')}>
            Last run: {run.summary}
          </p>
          {[...groups.entries()].map(([group, rows]) => (
            <div key={group} className="space-y-1">
              <h3 className="text-sm font-medium">{names[group] ? `${group}: ${names[group]}` : group}</h3>
              <table className="w-full text-sm">
                <tbody>
                  {rows.map((row) => (
                    <Row key={row.id} row={row} />
                  ))}
                </tbody>
              </table>
            </div>
          ))}
          {Object.entries(run.crashes).map(([service, crash]) => (
            <p key={service} className="text-sm text-destructive">
              {service} logged an error during the run: {crash}
            </p>
          ))}
          {run.log && (
            <pre className="max-h-64 overflow-auto rounded-xl bg-background p-3 font-mono text-xs">
              {run.log}
            </pre>
          )}
        </div>
      )}
      {data.open && (data.open.failures.length > 0 || data.open.gaps.length > 0) && (
        <Accept name={name} open={data.open} running={running} />
      )}
      {(data.accepted.tests.length > 0 || data.accepted.gaps.length > 0) && (
        <div className="space-y-1 text-sm text-muted-foreground">
          {data.accepted.tests.length > 0 && <p>Accepted failing system tests: {data.accepted.reason}</p>}
          {data.accepted.gaps.map((gap) => (
            <p key={gap.element}>
              Accepted: {gap.gap} ({gap.reason})
            </p>
          ))}
        </div>
      )}
    </section>
  )
}

/** A test's name, which may break after an underscore (they're long, the column is narrow). */
export function TestName({ name }: { name: string }) {
  const parts = name.split('_')
  return (
    <span className="font-mono text-xs">
      {parts.map((part, index) => (
        <span key={index}>
          {part}
          {index < parts.length - 1 && (
            <>
              _<wbr />
            </>
          )}
        </span>
      ))}
    </span>
  )
}

/** The IDs a test verifies; each stays whole (REQ-005-AC2 doesn't break at its dashes). */
export function Verifies({ ids }: { ids: string[] }) {
  return (
    <span>
      {ids.map((id, index) => (
        <span key={id} className="whitespace-nowrap">
          {index ? ', ' : ''}
          {id}
        </span>
      ))}
    </span>
  )
}

function Row({ row }: { row: SystemRow }) {
  const { element, setElement } = useSelection()
  return (
    <>
      <tr className="border-b last:border-0">
        <td className={cn('w-20 py-1.5 text-xs', STATUS[row.status])}>{row.status}</td>
        <td className="py-1.5">
          <TestName name={row.name} />
          {row.level === 'browser' && <span className="chip-glass ml-2 text-[10px]">browser</span>}
          <div className="mt-0.5 text-xs text-muted-foreground">
            <Verifies ids={row.verifies} />
          </div>
        </td>
        <td className="w-16 py-1.5 text-right text-xs tabular-nums text-muted-foreground">{row.seconds}s</td>
        <td className="w-10 py-1.5 text-right">
          <Button
            size="icon-xs"
            variant={element === row.id ? 'brand' : 'ghost'}
            aria-label={`Ask about ${row.name}`}
            onClick={() => setElement(element === row.id ? null : row.id)}
          >
            <MessageSquare />
          </Button>
        </td>
      </tr>
      {row.message && row.status !== 'passed' && (
        <tr>
          <td colSpan={4}>
            <pre className="mb-2 max-h-40 overflow-auto rounded-lg bg-background p-2 font-mono text-xs">
              {row.message}
            </pre>
          </td>
        </tr>
      )}
    </>
  )
}

function Accept({
  name,
  open,
  running,
}: {
  name: string
  open: { failures: string[]; gaps: string[] }
  running: boolean
}) {
  const action = useAction(name)
  const [reason, setReason] = useState('')
  const parts = [
    open.failures.length ? `${open.failures.length} failure(s)` : '',
    open.gaps.length ? `${open.gaps.length} use case(s) without a system test` : '',
  ].filter(Boolean)
  return (
    <form
      className="flex flex-wrap items-center gap-2"
      onSubmit={(e) => {
        e.preventDefault()
        action.mutate({ path: '/system-tests/accept', body: { reason } }, { onSuccess: () => setReason('') })
      }}
    >
      {open.gaps.length > 0 && <p className="w-full text-sm text-warning">{open.gaps.join(' ')}</p>}
      <Input
        aria-label="Why is this acceptable? (system tests)"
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
