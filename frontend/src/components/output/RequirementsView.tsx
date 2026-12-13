import { Save, Scale, ScanSearch, Sparkles, Wand2 } from 'lucide-react'
import { useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

import { NextBeam } from '@/components/approvals/ApprovalsPanel'
import { Proposals } from '@/components/artefact/Proposals'
import { Findings } from '@/components/design/Findings'
import { QuestionForm } from '@/components/QuestionForm'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { useAction, useFile, useJob, useRequirements, useRequirementsDocument } from '@/lib/queries'
import { useTheme } from '@/lib/theme-context'
import type {
  RequirementRow,
  RequirementsConflict,
  RequirementsFindings,
  RequirementsReview,
} from '@/lib/types'

const REQUIREMENTS_FILE = 'requirements/requirements.yaml'

/** P1: the analyst's questions, then the requirements as a document, a table, and YAML. */
export function RequirementsView({ name }: { name: string }) {
  const state = useRequirements(name)
  const job = useJob(name)
  const action = useAction(name)
  const { theme } = useTheme()
  const running = job.data?.status === 'running'
  const data = state.data

  if (state.error) return <p className="text-destructive">{state.error.message}</p>
  if (!data) return null

  if (data.questions.length) {
    return (
      <NextBeam active={!running} theme={theme}>
        <section aria-label="Questions" className="space-y-5 rounded-[18px] bg-card p-6">
          <div>
            <h2 className="text-lg">Questions from the Requirements Analyst</h2>
            <p className="text-sm text-muted-foreground">
              Round {data.round} of at most {data.max_rounds}. Answer what you can; skip what you don’t know.
            </p>
          </div>
          <QuestionForm
            key={data.questions.map((q) => q.id).join()}
            questions={data.questions}
            disabled={running || action.isPending}
            onSubmit={(answers) => action.mutate({ path: '/requirements/answers', body: { answers } })}
          />
          <Button
            variant="ghost"
            disabled={running}
            onClick={() => action.mutate({ path: '/requirements/draft' })}
          >
            Enough questions, write the draft
          </Button>
        </section>
      </NextBeam>
    )
  }

  if (!data.has_requirements) {
    return (
      <NextBeam active={!running} theme={theme}>
        <section className="space-y-4 rounded-[18px] bg-card p-6">
          <p className="text-muted-foreground">
            {data.rounds_done === 0
              ? 'The Requirements Analyst reads your description and asks what’s unclear.'
              : 'Your answers are saved. Let the analyst continue.'}
          </p>
          <div className="flex gap-2">
            <Button disabled={running} onClick={() => action.mutate({ path: '/requirements/start' })}>
              <Sparkles /> {data.rounds_done === 0 ? 'Let the analyst read the description' : 'Continue'}
            </Button>
            {data.rounds_done > 0 && (
              <Button
                variant="ghost"
                disabled={running}
                onClick={() => action.mutate({ path: '/requirements/draft' })}
              >
                Enough questions, write the draft
              </Button>
            )}
          </div>
        </section>
      </NextBeam>
    )
  }

  return (
    <section aria-label="Requirements" className="space-y-4">
      <Quality problems={data.problems} openQuestions={data.open_questions} />
      <ConflictReview
        name={name}
        review={data.review}
        conflicts={data.conflicts ?? []}
        canReview={data.can_review}
        running={running}
      />
      <RequirementsReviewer
        name={name}
        review={data.findings_review ?? null}
        canReview={data.can_review}
        running={running}
      />
      <Proposals name={name} artefact="requirements" />
      <Tabs defaultValue="document">
        <TabsList>
          <TabsTrigger value="document">Document</TabsTrigger>
          <TabsTrigger value="table">Quick edit</TabsTrigger>
          <TabsTrigger value="yaml">requirements.yaml</TabsTrigger>
        </TabsList>
        <TabsContent value="document">
          <Document name={name} />
        </TabsContent>
        <TabsContent value="table">
          {/* A new key when the saved rows change: the table starts again from them. */}
          <RequirementsTable
            key={JSON.stringify(data.rows)}
            name={name}
            rows={data.rows}
            disabled={running}
          />
        </TabsContent>
        <TabsContent value="yaml">
          <YamlEditor name={name} disabled={running} />
        </TabsContent>
      </Tabs>
    </section>
  )
}

function Quality({
  problems,
  openQuestions,
}: {
  problems: { message: string; blocking: boolean }[]
  openQuestions: string[]
}) {
  if (!problems.length && !openQuestions.length) {
    return <p className="chip-glass text-success">Quality check: no problems found</p>
  }
  return (
    <div className="space-y-2 rounded-2xl bg-card p-5 text-sm">
      {openQuestions.length > 0 && (
        <p className="text-muted-foreground">
          {openQuestions.length} question(s) are still open: {openQuestions.join(', ')}. Answer them in the
          chat if they matter.
        </p>
      )}
      {problems.map((problem, index) => (
        <p key={index} className={problem.blocking ? 'text-destructive' : 'text-warning'}>
          {problem.blocking ? 'Problem: ' : 'Warning: '}
          {problem.message}
        </p>
      ))}
    </div>
  )
}

/**
 * Step 62 (Karla's idea): a review like one of a pull request. The Requirements Reviewer
 * comments on what a developer or tester would trip over; each finding has Fix (the
 * analyst proposes the change) and Ignore. It never blocks the approval.
 */
function RequirementsReviewer({
  name,
  review,
  canReview,
  running,
}: {
  name: string
  review: RequirementsFindings | null
  canReview: boolean
  running: boolean
}) {
  const action = useAction(name)
  return (
    <section aria-label="Requirements review" className="space-y-4 rounded-2xl bg-card p-5">
      <div className="flex flex-wrap items-center gap-3">
        <div>
          <h2 className="font-medium">Requirements Reviewer</h2>
          <p className="text-sm text-muted-foreground">
            {review
              ? review.outdated
                ? 'The last review is of an earlier version of the requirements.'
                : review.summary
              : 'Like a pull request review: missing rules, criteria a tester can’t check, limits tested on one side.'}
          </p>
        </div>
        <Button
          className="ml-auto"
          variant="secondary"
          disabled={running || !canReview}
          onClick={() => action.mutate({ path: '/requirements/findings/review' })}
        >
          <ScanSearch /> {review ? 'Review requirements again' : 'Review requirements'}
        </Button>
      </div>
      {review && (
        <Findings
          name={name}
          findings={review.findings}
          canFix={review.can_fix}
          fixReason={review.fix_reason}
          path="/requirements/findings"
        />
      )}
    </section>
  )
}

/** Step 36: the analyst looks for requirements that clash or say the same thing twice. */
function ConflictReview({
  name,
  review,
  conflicts,
  canReview,
  running,
}: {
  name: string
  review: RequirementsReview | null
  conflicts: RequirementsConflict[]
  canReview: boolean
  running: boolean
}) {
  const action = useAction(name)
  // 2026-12-11: resolved by a button, not only by asking in the chat.
  const resolve = (keys: string[] | null) =>
    action.mutate({ path: '/requirements/conflicts/resolve', body: { keys } })
  return (
    <section aria-label="Conflicts and overlaps" className="space-y-2 rounded-2xl bg-card p-5 text-sm">
      <div className="flex flex-wrap items-center gap-3">
        <Button
          size="sm"
          variant="secondary"
          disabled={running || !canReview}
          onClick={() => action.mutate({ path: '/requirements/review' })}
        >
          <Scale /> {review ? 'Look for conflicts again' : 'Look for conflicts'}
        </Button>
        {conflicts.length > 1 && (
          <Button size="sm" disabled={running} onClick={() => resolve(null)}>
            <Wand2 /> Resolve all {conflicts.length}
          </Button>
        )}
        <span className="text-xs text-muted-foreground">
          After every change, the analyst looks for rules that clash or are stated twice; limits that can’t
          all be true are found without AI. Warnings only.
        </span>
      </div>
      {review && (
        <>
          {!review.current && (
            <p className="text-warning">The requirements changed since this review. Look again.</p>
          )}
          <p className="text-muted-foreground">{review.summary}</p>
          {!review.current &&
            review.findings.map((finding, index) => (
              <p key={index} className="text-muted-foreground line-through">
                {finding.kind === 'conflict' ? 'Conflict' : 'Overlap'} ({finding.ids.join(', ')}):{' '}
                {finding.reason}
              </p>
            ))}
        </>
      )}
      {conflicts.length > 0 ? (
        <ul className="space-y-2">
          {conflicts.map((conflict) => (
            <li key={conflict.key} className="flex flex-wrap items-start gap-2">
              <span className="min-w-0 flex-1 text-warning">
                {conflict.kind === 'conflict' ? 'Conflict' : 'Overlap'} ({conflict.ids.join(', ')}):{' '}
                {conflict.reason}
              </span>
              <Button
                size="xs"
                variant="secondary"
                disabled={running}
                aria-label={`Resolve ${conflict.kind} ${conflict.ids.join(', ')}`}
                onClick={() => resolve([conflict.key])}
              >
                <Wand2 /> Resolve
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        review?.current && <p className="text-success">No conflicts or overlaps found.</p>
      )}
    </section>
  )
}

function Document({ name }: { name: string }) {
  const document = useRequirementsDocument(name)
  return (
    <article className="prose-doc rounded-2xl bg-card p-6 text-sm leading-relaxed">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{document.data?.markdown ?? ''}</ReactMarkdown>
    </article>
  )
}

/** Titles, types, priorities, and descriptions; the criteria are edited in the YAML. */
export function RequirementsTable({
  name,
  rows,
  disabled,
}: {
  name: string
  rows: RequirementRow[]
  disabled: boolean
}) {
  const [edited, setEdited] = useState(rows)
  const action = useAction(name)
  const changed = JSON.stringify(edited) !== JSON.stringify(rows)

  function update(index: number, field: keyof RequirementRow, value: string) {
    setEdited((current) => current.map((row, i) => (i === index ? { ...row, [field]: value } : row)))
  }

  return (
    <div className="space-y-3 rounded-2xl bg-card p-4">
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-muted-foreground">
            <tr>
              <th className="p-2">ID</th>
              <th className="min-w-56 p-2">Title</th>
              <th className="p-2">Type</th>
              <th className="p-2">Priority</th>
              <th className="min-w-80 p-2">Description</th>
            </tr>
          </thead>
          <tbody>
            {edited.map((row, index) => (
              <tr key={row.id} className="align-top">
                <td className="whitespace-nowrap p-2 font-mono text-xs">{row.id}</td>
                <td className="p-2">
                  <Input
                    aria-label={`${row.id} title`}
                    value={row.title}
                    onChange={(e) => update(index, 'title', e.target.value)}
                    className="bg-background"
                  />
                </td>
                <td className="p-2">
                  <select
                    aria-label={`${row.id} type`}
                    value={row.type}
                    onChange={(e) => update(index, 'type', e.target.value)}
                    className="h-9 rounded-md border bg-background px-2"
                  >
                    <option value="functional">functional</option>
                    <option value="non-functional">non-functional</option>
                  </select>
                </td>
                <td className="p-2">
                  <select
                    aria-label={`${row.id} priority`}
                    value={row.priority}
                    onChange={(e) => update(index, 'priority', e.target.value)}
                    className="h-9 rounded-md border bg-background px-2"
                  >
                    <option value="must">must</option>
                    <option value="should">should</option>
                    <option value="could">could</option>
                  </select>
                </td>
                <td className="p-2">
                  <Textarea
                    aria-label={`${row.id} description`}
                    value={row.description}
                    onChange={(e) => update(index, 'description', e.target.value)}
                    rows={2}
                    className="min-h-9 bg-background"
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex items-center gap-3">
        <Button
          size="sm"
          disabled={!changed || disabled || action.isPending}
          onClick={() =>
            action.mutate({ method: 'put', path: '/requirements/table', body: { rows: edited } })
          }
        >
          <Save /> Save the table
        </Button>
        {changed && (
          <Button size="sm" variant="ghost" onClick={() => setEdited(rows)}>
            Undo my edits
          </Button>
        )}
      </div>
    </div>
  )
}

/** The whole file, validated on save and kept to the ID rules (R11). */
function YamlEditor({ name, disabled }: { name: string; disabled: boolean }) {
  const file = useFile(name, REQUIREMENTS_FILE)
  if (!file.data) return null
  // A new key when the saved file changes (an accepted proposal, an edit elsewhere): the
  // editor starts again from it instead of saving over the newer version.
  return <YamlText key={file.data.text ?? ''} name={name} saved={file.data.text ?? ''} disabled={disabled} />
}

function YamlText({ name, saved, disabled }: { name: string; saved: string; disabled: boolean }) {
  const [text, setText] = useState(saved)
  const action = useAction(name)
  const changed = text !== saved
  return (
    <div className="space-y-3 rounded-2xl bg-card p-4">
      <Textarea
        aria-label="requirements.yaml"
        value={text}
        onChange={(e) => setText(e.target.value)}
        spellCheck={false}
        className="min-h-96 bg-background font-mono text-xs"
      />
      <p className="text-xs text-muted-foreground">
        Saving counts as your edit. IDs are given by the environment: new elements get the next free one.
      </p>
      <Button
        size="sm"
        disabled={!changed || disabled || action.isPending}
        onClick={() =>
          action.mutate({
            method: 'put',
            path: '/artefacts/requirements/files',
            body: { path: REQUIREMENTS_FILE, text },
          })
        }
      >
        <Save /> Save
      </Button>
    </div>
  )
}
