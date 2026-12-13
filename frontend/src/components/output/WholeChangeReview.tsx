import { useQuery } from '@tanstack/react-query'
import { Check, CircleCheck, CircleX, LoaderCircle, Undo2 } from 'lucide-react'
import { useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

import { FileDiff } from '@/components/artefact/Editors'
import { ChangeLegend, ChangeList } from '@/components/design/ChangeColors'
import { Diagram, type RenderedDiagram } from '@/components/design/Diagram'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { api, projectPath } from '@/lib/api'
import { keys, useAction, useJob } from '@/lib/queries'
import { cn } from '@/lib/utils'

interface ReviewStep {
  index: number
  artefact: string
  label: string
  agent: string
  action: 'update' | 'keep'
  instruction: string
  reply: string
  status: string
  approved: boolean
  checks: { name: string; ok: boolean; text: string }[]
  changes: string[]
  files: { path: string; how: string; before: string; after: string }[]
  diagrams: {
    title: string
    changes: string[]
    current: RenderedDiagram | null
    proposed: RenderedDiagram | null
  }[]
  renderer_note: string | null
  because: { element: string; because: string[] }[]
}

interface Review {
  change: { id: string; summary: string; request: string; kind: string }
  status: 'preparing' | 'ready' | 'stopped'
  stopped: { step: number | null; artefact: string | null; reason: string } | null
  branch: string
  approvals: string[]
  steps: ReviewStep[]
}

const STATUS: Record<string, string> = {
  changed: 'changed',
  kept: 'kept, approved again',
  stopped: 'stopped here',
  'not reached': 'not reached',
  'no change': 'no change',
}

/**
 * Step 41: a whole change on one page. Every step from top to bottom (what changed, the
 * diagrams before and after, the files, each step's checks, and the trace links that say why
 * something later changed), and one decision: accept and approve it all, or reject a step and
 * go on step by step from there.
 */
export function WholeChangeReview({ name }: { name: string }) {
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const review = useQuery({
    queryKey: keys.part(name, 'change-review'),
    queryFn: () => api.get<Review | null>(projectPath(name, '/change/review')),
    // While it is prepared, the steps fill in as they are done in the preview.
    refetchInterval: (query) => (query.state.data?.status === 'preparing' ? 3000 : false),
  })
  const action = useAction(name)
  const data = review.data
  if (!data) return null
  const post = (path: string, body?: unknown) => action.mutate({ path: `/change/${path}`, body })
  const stoppedAt = data.stopped?.step
  const unchanged = data.steps.filter((step) => step.status === 'no change')

  return (
    <section aria-label="Review of the whole change" className="space-y-4 rounded-2xl bg-card p-5">
      <header className="space-y-1">
        <div className="text-xs text-muted-foreground">
          {data.change.kind}: “{data.change.request}”
        </div>
        <h2 className="text-lg">
          Change {data.change.id}: {data.change.summary}
        </h2>
        {data.status === 'preparing' && (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <LoaderCircle className="size-4 animate-spin text-brand" /> Preparing the whole change: each step
            works on the one before it, in a preview. Nothing in the project changes yet.
          </p>
        )}
        {data.status === 'ready' && (
          <p className="text-sm">
            Every step is prepared and its checks passed. Nothing is accepted or approved yet: that is your
            decision.
            {unchanged.length > 0 &&
              ` ${unchanged.map((s) => `Step ${s.index + 1} (${s.label})`).join(', ')} changed nothing: read the agent’s answer before you accept.`}
          </p>
        )}
        {data.status === 'stopped' && data.stopped && (
          <p role="alert" className="text-sm text-warning">
            Stopped
            {stoppedAt != null ? ` at step ${stoppedAt + 1} (${data.steps[stoppedAt]?.label})` : ''}:{' '}
            {data.stopped.reason}
          </p>
        )}
      </header>

      <Decision data={data} running={running || action.isPending} post={post} />

      <ol className="space-y-4">
        {data.steps.map((step) => (
          <StepReview
            key={step.index}
            step={step}
            canReject={data.status !== 'preparing' && !running && step.status !== 'not reached'}
            onReject={(note) => post('reject', { step: step.index, note })}
          />
        ))}
      </ol>

      {data.status === 'ready' && <Decision data={data} running={running || action.isPending} post={post} />}
    </section>
  )
}

function Decision({
  data,
  running,
  post,
}: {
  data: Review
  running: boolean
  post: (path: string, body?: unknown) => void
}) {
  if (data.status === 'ready') {
    return (
      <div className="flex flex-wrap items-center gap-3 rounded-xl bg-background p-4">
        <Button disabled={running} onClick={() => post('accept-all')}>
          <Check /> Accept and approve all
        </Button>
        <span className="text-xs text-muted-foreground">
          Approves {data.approvals.join(', ')}, one commit per step, in this order. Or reject a step below:
          what comes before it is accepted, and the change goes on step by step from there.
        </span>
      </div>
    )
  }
  if (data.status === 'stopped') {
    return (
      <div className="flex flex-wrap items-center gap-3 rounded-xl bg-background p-4">
        <Button disabled={running} onClick={() => post('reject', { step: null })}>
          Keep what was prepared and go on step by step
        </Button>
        <span className="text-xs text-muted-foreground">
          Its steps are accepted and approved as far as they passed; the change plan then shows what is next.
          Or reject a step below to redo it from there.
        </span>
      </div>
    )
  }
  return null
}

function StepReview({
  step,
  canReject,
  onReject,
}: {
  step: ReviewStep
  canReject: boolean
  onReject: (note: string) => void
}) {
  const [rejecting, setRejecting] = useState(false)
  const [note, setNote] = useState('')
  const dim = step.status === 'not reached'
  return (
    <li>
      <article
        aria-label={`Step ${step.index + 1}: ${step.label}`}
        className={cn('space-y-3 rounded-xl bg-background p-4 text-sm', dim && 'opacity-60')}
      >
        <header className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h3 className="font-medium">
            {step.index + 1}. {step.label.charAt(0).toUpperCase() + step.label.slice(1)}
          </h3>
          <span className="text-xs text-muted-foreground">
            {step.agent} | {step.action === 'update' ? 'update' : 'keep'} |{' '}
            {STATUS[step.status] ?? step.status}
            {step.approved ? ', approved with the rest' : ''}
          </span>
        </header>
        <p className="text-muted-foreground">{step.instruction}</p>

        {step.checks.length > 0 && (
          <ul aria-label="Checks" className="space-y-1">
            {step.checks.map((check) => (
              <li key={check.name} className="flex items-start gap-2">
                {check.ok ? (
                  <CircleCheck className="mt-0.5 size-4 shrink-0 text-success" aria-label="passed" />
                ) : (
                  <CircleX className="mt-0.5 size-4 shrink-0 text-destructive" aria-label="failed" />
                )}
                <span>
                  <span className="font-medium">{check.name}:</span> {check.text}
                </span>
              </li>
            ))}
          </ul>
        )}

        {step.changes.length > 0 && (
          <div>
            <h4 className="text-xs font-medium text-muted-foreground">What changed</h4>
            <ul className="list-disc pl-5">
              {step.changes.map((change) => (
                <li key={change}>{change}</li>
              ))}
            </ul>
          </div>
        )}

        {step.because.length > 0 && (
          <div>
            <h4 className="text-xs font-medium text-muted-foreground">Why (trace links)</h4>
            <ul aria-label="Trace links" className="list-disc pl-5">
              {step.because.map((link) => (
                <li key={link.element}>
                  {link.element}: because {link.because.join(', ')} changed
                </li>
              ))}
            </ul>
          </div>
        )}

        {step.renderer_note && <p className="text-xs text-warning">{step.renderer_note}</p>}
        {step.diagrams.length > 0 && <ChangeLegend />}
        {step.diagrams.map((diagram) => (
          <div key={diagram.title} className="space-y-2">
            <h4 className="font-medium">{diagram.title}</h4>
            {diagram.changes.length > 0 && <ChangeList changes={diagram.changes} className="text-xs" />}
            <div className="grid gap-3 lg:grid-cols-2">
              {(['current', 'proposed'] as const).map((side) => (
                <div key={side} className="space-y-1">
                  <span className="text-xs text-muted-foreground">
                    {side === 'current' ? 'before' : 'after'}
                  </span>
                  {diagram[side] ? (
                    <Diagram diagram={diagram[side]!} height={260} />
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      {side === 'current' ? '(new)' : '(removed)'}
                    </p>
                  )}
                </div>
              ))}
            </div>
          </div>
        ))}

        {step.files.length > 0 && (
          <div className="space-y-1">
            <h4 className="text-xs font-medium text-muted-foreground">Files ({step.files.length})</h4>
            {step.files.map((file) => (
              <details key={file.path} open={step.files.length <= 2}>
                <summary className="cursor-pointer font-mono text-xs">
                  {file.path} <span className="text-muted-foreground">({file.how})</span>
                </summary>
                <FileDiff path={file.path} original={file.before} modified={file.after} height={240} />
              </details>
            ))}
          </div>
        )}

        {step.reply && (
          <details open={step.status === 'no change' || step.status === 'stopped'}>
            <summary className="cursor-pointer text-xs">{step.agent}’s answer</summary>
            <div className="prose-chat mt-1 text-xs">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{step.reply}</ReactMarkdown>
            </div>
          </details>
        )}

        {canReject &&
          (rejecting ? (
            <div className="space-y-2">
              <Textarea
                aria-label={`Why step ${step.index + 1} is rejected`}
                placeholder="What should the agent do differently? (optional, it gets this note)"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                rows={2}
                className="bg-card text-sm"
              />
              <div className="flex gap-2">
                <Button size="sm" variant="secondary" onClick={() => onReject(note)}>
                  <Undo2 /> Reject step {step.index + 1}, go on step by step
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setRejecting(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setRejecting(true)}
              aria-label={`Reject step ${step.index + 1}`}
            >
              <Undo2 /> Reject this step
            </Button>
          ))}
      </article>
    </li>
  )
}
