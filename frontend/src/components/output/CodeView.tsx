import { useQuery } from '@tanstack/react-query'
import { Check, MessageSquare, RefreshCw, ScanSearch, Sparkles, Wrench } from 'lucide-react'
import { useState } from 'react'
import { useSearchParams } from 'react-router'

import { ArtefactFiles } from '@/components/artefact/ArtefactFiles'
import { Proposals } from '@/components/artefact/Proposals'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api, projectPath } from '@/lib/api'
import { keys, useAction, useJob } from '@/lib/queries'
import { useSelection } from '@/lib/selection'

interface CodeState {
  language_note: string | null
  has_code: boolean
  can_write: boolean
  blocked: string | null
  stale: { can_update: boolean; text: string } | null
  structure:
    | { supported: false; note: string }
    | {
        supported: true
        note: string
        differences: { kind: string; element: string; message: string; accepted: boolean }[]
        open: string[]
        only_syntax: boolean
        fix_refusal?: string | null
      }
    | null
  quality?: Quality
}

/** Step 38: one finding of the linter or the type checker. */
interface Finding {
  tool: string
  file: string
  line: number
  code: string
  message: string
  severity: 'error' | 'warning'
  text: string
  key: string
  accepted: boolean
}

type Quality =
  | { supported: false; note: string }
  | {
      supported: true
      current: boolean
      checked: string | null
      note: string | null
      errors: Finding[]
      warnings: Finding[]
      open: number
      accepted_note: string
      fix_refusal?: string | null
    }

/** P4: the Developer, the structure check against the design, and the code with its trace tags. */
export function CodeView({ name }: { name: string }) {
  const state = useQuery({
    queryKey: keys.part(name, 'code'),
    queryFn: () => api.get<CodeState | null>(projectPath(name, '/code')),
  })
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const data = state.data
  if (data === null)
    return <p className="rounded-2xl bg-card p-6 text-sm text-muted-foreground">There is no design yet.</p>
  if (!data) return null
  return (
    <div className="space-y-4">
      {data.language_note && (
        <p className="rounded-2xl bg-card p-4 text-sm text-warning">{data.language_note}</p>
      )}
      {!data.has_code && (data.can_write || data.blocked) && (
        <div className="flex flex-wrap items-center gap-4 rounded-2xl bg-card p-6">
          <p className="text-sm text-muted-foreground">
            {data.blocked ?? 'The Developer writes the code from the approved design.'}
          </p>
          {data.can_write && (
            <Button disabled={running} onClick={() => action.mutate({ path: '/code/write' })}>
              <Sparkles /> Write the code
            </Button>
          )}
        </div>
      )}
      {data.stale && (
        <div className="flex flex-wrap items-center gap-4 rounded-2xl bg-card p-5">
          <p className="text-sm text-warning">{data.stale.text}</p>
          {data.stale.can_update && (
            <Button size="sm" disabled={running} onClick={() => action.mutate({ path: '/code/update' })}>
              <RefreshCw /> Update the code from the design
            </Button>
          )}
        </div>
      )}
      <Proposals name={name} artefact="code" />
      {data.structure && <Structure name={name} structure={data.structure} running={running} />}
      {data.quality && data.has_code && <QualityCheck name={name} quality={data.quality} running={running} />}
      {data.has_code && (
        <ArtefactFiles
          name={name}
          artefact="code"
          order={(files) =>
            [...files].sort(
              (a, b) => Number(!a.startsWith('src/')) - Number(!b.startsWith('src/')) || a.localeCompare(b),
            )
          }
          aside={(path) => <Elements name={name} path={path} />}
        />
      )}
    </div>
  )
}

function Structure({
  name,
  structure,
  running,
}: {
  name: string
  structure: NonNullable<CodeState['structure']>
  running: boolean
}) {
  const action = useAction(name)
  const [note, setNote] = useState('')
  if (!structure.supported)
    return <p className="rounded-2xl bg-card p-4 text-sm text-muted-foreground">{structure.note}</p>
  if (!structure.differences.length) {
    return <p className="chip-glass text-success">Structure check: the code matches the design</p>
  }
  const open = structure.open.length
  return (
    <details className="rounded-2xl bg-card p-5" open={open > 0}>
      <summary className="cursor-pointer text-sm">
        {open
          ? `Structure check: ${open} difference(s) from the design`
          : `Structure check: you accepted ${structure.differences.length} difference(s)${structure.note ? `. Your note: ${structure.note}` : ''}`}
      </summary>
      <ul className="mt-3 space-y-1 text-sm">
        {structure.differences.map((d) => (
          <li key={d.message} className={d.accepted ? 'text-muted-foreground' : ''}>
            {d.accepted ? '✓ accepted: ' : ''}
            {d.message}
          </li>
        ))}
      </ul>
      {open > 0 && (
        <div className="mt-4 flex flex-wrap items-center gap-2">
          {structure.fix_refusal ? (
            <span className="text-xs text-muted-foreground">{structure.fix_refusal}</span>
          ) : (
            <Button size="sm" disabled={running} onClick={() => action.mutate({ path: '/code/fix' })}>
              <Wrench /> Fix them
            </Button>
          )}
          {structure.only_syntax ? (
            <span className="text-xs text-muted-foreground">
              A file with a syntax error can’t be accepted: it wouldn’t run.
            </span>
          ) : (
            <>
              <Input
                aria-label="Why the differences are fine"
                placeholder="Why is this fine? (optional, saved as a note)"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                className="h-8 max-w-80 bg-background"
              />
              <Button
                size="sm"
                variant="ghost"
                disabled={running}
                onClick={() => action.mutate({ path: '/code/accept', body: { note } })}
              >
                <Check /> Accept these differences
              </Button>
            </>
          )}
        </div>
      )}
    </details>
  )
}

/** The classes and methods in the open file, with their trace tags: jump to one, or ask about it. */
/** Step 38: the linter and the type checker. Errors block the approval (or are accepted with
 * a reason); warnings are shown, never blocking. */
function QualityCheck({ name, quality, running }: { name: string; quality: Quality; running: boolean }) {
  const action = useAction(name)
  const [note, setNote] = useState('')
  if (!quality.supported)
    return <p className="rounded-2xl bg-card p-4 text-sm text-muted-foreground">{quality.note}</p>
  const check = (
    <Button
      size="sm"
      variant="secondary"
      disabled={running}
      onClick={() => action.mutate({ path: '/code/quality' })}
    >
      <ScanSearch /> {quality.checked ? 'Check again' : 'Check now'}
    </Button>
  )
  if (!quality.current)
    return (
      <div className="flex flex-wrap items-center gap-3 rounded-2xl bg-card p-4 text-sm">
        <span className="text-muted-foreground">
          {quality.checked
            ? 'Lint and type check: the code changed since the last check.'
            : 'Lint and type check: not run on this code yet.'}{' '}
          Approving the code runs it first.
        </span>
        {check}
      </div>
    )
  const summary = quality.open
    ? `Lint and type check: ${quality.open} error(s), ${quality.warnings.length} warning(s)`
    : quality.errors.length
      ? `Lint and type check: you accepted ${quality.errors.length} error(s)${quality.accepted_note ? `. Your reason: ${quality.accepted_note}` : ''}; ${quality.warnings.length} warning(s)`
      : `Lint and type check: no errors, ${quality.warnings.length} warning(s)`
  return (
    <details className="rounded-2xl bg-card p-5" open={quality.open > 0}>
      <summary
        className={quality.open ? 'cursor-pointer text-sm text-destructive' : 'cursor-pointer text-sm'}
      >
        {summary}
      </summary>
      <p className="mt-2 text-xs text-muted-foreground">
        Errors are what fails at run time for sure (an undefined name, a method that doesn’t exist, a call
        with the wrong arguments) and block the approval. Warnings (an unused import, a type annotation that
        doesn’t match) don’t.
        {quality.note ? ` ${quality.note}` : ''}
      </p>
      {quality.errors.length > 0 && (
        <ul className="mt-3 space-y-1 font-mono text-xs">
          {quality.errors.map((f) => (
            <li key={f.key + f.line} className={f.accepted ? 'text-muted-foreground' : 'text-destructive'}>
              {f.accepted ? '✓ accepted: ' : ''}
              {f.text}
            </li>
          ))}
        </ul>
      )}
      {quality.warnings.length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer text-xs text-muted-foreground">
            {quality.warnings.length} warning(s)
          </summary>
          <ul className="mt-1 space-y-0.5 font-mono text-xs text-warning">
            {quality.warnings.map((f) => (
              <li key={f.key + f.line}>{f.text}</li>
            ))}
          </ul>
        </details>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {quality.open > 0 &&
          (quality.fix_refusal ? (
            <span className="text-xs text-muted-foreground">{quality.fix_refusal}</span>
          ) : (
            <Button size="sm" disabled={running} onClick={() => action.mutate({ path: '/code/quality/fix' })}>
              <Wrench /> Fix them
            </Button>
          ))}
        {quality.open > 0 && (
          <>
            <Input
              aria-label="Why the errors are fine"
              placeholder="Why is this fine? (required)"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              className="h-8 max-w-80 bg-background"
            />
            <Button
              size="sm"
              variant="ghost"
              disabled={running || !note.trim()}
              onClick={() => action.mutate({ path: '/code/quality/accept', body: { note } })}
            >
              <Check /> Accept these errors
            </Button>
          </>
        )}
        {check}
      </div>
    </details>
  )
}

function Elements({ name, path }: { name: string; path: string }) {
  const elements = useQuery({
    queryKey: keys.part(name, `elements:${path}`),
    queryFn: () =>
      api.get<{ id: string; name: string; line: number; tags: string[] }[]>(
        projectPath(name, `/code/elements?path=${encodeURIComponent(path)}`),
      ),
  })
  const [params, setParams] = useSearchParams()
  const { element, setElement } = useSelection()
  const list = elements.data ?? []
  return (
    <div className="space-y-1.5">
      {list.map((item) => (
        <div key={item.id} className="flex flex-wrap items-center gap-2 text-xs">
          <button
            type="button"
            className="font-mono hover:underline"
            onClick={() => {
              params.set('file', path)
              params.set('line', String(item.line))
              setParams(params, { replace: true })
            }}
          >
            {item.name}
          </button>
          <span className="text-muted-foreground">line {item.line}</span>
          {item.tags.length ? (
            item.tags.map((tag) => (
              <span key={tag} className="chip-glass font-mono">
                {tag}
              </span>
            ))
          ) : (
            <span className="chip-glass text-warning">no trace tag</span>
          )}
        </div>
      ))}
      <Button
        size="xs"
        variant={element === `file:${path}` ? 'brand' : 'ghost'}
        onClick={() => setElement(element === `file:${path}` ? null : `file:${path}`)}
      >
        <MessageSquare /> Ask about this file
      </Button>
      {list.length > 0 && (
        <select
          aria-label="Ask about a class or method"
          value={list.some((i) => i.id === element) ? (element ?? '') : ''}
          onChange={(e) => setElement(e.target.value || null)}
          className="ml-2 h-6 rounded-full border bg-background px-2 text-xs"
        >
          <option value="">or a class or method …</option>
          {list.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
      )}
    </div>
  )
}
