import { useQuery } from '@tanstack/react-query'
import { Check } from 'lucide-react'

import { FileDiff } from '@/components/artefact/Editors'
import { ChangeLegend, ChangeList } from '@/components/design/ChangeColors'
import { Diagram, type RenderedDiagram } from '@/components/design/Diagram'
import { type Finding, Findings } from '@/components/design/Findings'
import { Button } from '@/components/ui/button'
import { api, projectPath } from '@/lib/api'
import { keys, useAction, useArtefacts, useJob } from '@/lib/queries'
import type { ArtefactName } from '@/lib/types'

/** Step 50 (K3): the tests a proposal loosens (gone, skipped, fewer checks, more status codes). */
export interface Weakened {
  heading: string
  tests: string[]
}

interface ProposalDetail {
  id: string
  label: string
  files: string[]
  artefacts: string[]
  diff: string
  code_differences?: string[] | null
  weakened?: Weakened | null
  design?: {
    conflict?: string
    renderer_note?: string | null
    diagrams: {
      title: string
      changes: string[]
      current: RenderedDiagram | null
      proposed: RenderedDiagram | null
    }[]
    other_changes: string[]
    no_changes?: boolean
    decisions: string[]
    problems?: string[]
    review?: {
      summary: string
      rounds?: number | null
      findings: Finding[]
      reviewed_earlier_version: boolean
      can_fix: boolean
      fix_reason: string
    } | null
  }
}

/** The agents' proposed changes to an artefact (R5), each with Accept and Discard. */
export function Proposals({ name, artefact }: { name: string; artefact: ArtefactName }) {
  const artefacts = useArtefacts(name)
  const proposals = artefacts.data?.find((a) => a.artefact === artefact)?.proposals ?? []
  if (!proposals.length) return null
  return (
    <section aria-label="Proposed changes" className="space-y-4">
      {proposals.map((proposal) => (
        <ProposalCard key={proposal.id} name={name} id={proposal.id} />
      ))}
    </section>
  )
}

export function ProposalCard({ name, id }: { name: string; id: string }) {
  const detail = useQuery({
    queryKey: keys.part(name, `proposal:${id}`),
    queryFn: () => api.get<ProposalDetail>(projectPath(name, `/proposals/${id}`)),
  })
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const data = detail.data
  if (!data) return null
  return (
    <article className="space-y-4 rounded-2xl bg-card p-5">
      <header className="flex flex-wrap items-center gap-3">
        <div className="min-w-0">
          <div className="text-xs text-muted-foreground">Proposed change</div>
          <h3 className="font-medium">{data.label}</h3>
        </div>
        <div className="ml-auto flex gap-2">
          <Button
            size="sm"
            variant={data.weakened ? 'secondary' : 'default'}
            disabled={running}
            onClick={() => action.mutate({ path: `/proposals/${id}/accept` })}
          >
            <Check /> {data.weakened ? 'Accept anyway' : 'Accept'}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={running}
            onClick={() => action.mutate({ path: `/proposals/${id}/discard` })}
          >
            Discard
          </Button>
        </div>
      </header>
      {data.weakened && <WeakenedTests weakened={data.weakened} />}
      {data.design && <DesignChanges name={name} id={id} design={data.design} />}
      {data.code_differences && data.code_differences.length > 0 && (
        <div className="rounded-xl bg-background p-4 text-sm">
          <p className="text-warning">
            Structure check: this change adds {data.code_differences.length} difference(s) from the design.
          </p>
          <ul className="mt-2 list-disc pl-5">
            {data.code_differences.map((message) => (
              <li key={message}>{message}</li>
            ))}
          </ul>
        </div>
      )}
      {data.code_differences && data.code_differences.length === 0 && (
        <p className="chip-glass text-success">
          Structure check: this change adds no differences from the design
        </p>
      )}
      <details open={!data.design}>
        <summary className="cursor-pointer text-sm text-muted-foreground">
          {data.files.length} file(s): {data.files.join(', ')}
        </summary>
        <div className="mt-3 space-y-3">
          {data.files.map((path) => (
            <ProposedFile key={path} name={name} id={id} path={path} />
          ))}
        </div>
      </details>
    </article>
  )
}

/** Above the diff: the tests the change loosens, so it isn't accepted without seeing it. */
export function WeakenedTests({ weakened }: { weakened: Weakened }) {
  return (
    <div role="alert" className="rounded-xl bg-warning/10 p-4 text-sm">
      <p className="font-medium text-warning">{weakened.heading}</p>
      <ul className="mt-2 list-disc pl-5">
        {weakened.tests.map((line) => (
          <li key={line} className="break-words">
            {line}
          </li>
        ))}
      </ul>
    </div>
  )
}

function ProposedFile({ name, id, path }: { name: string; id: string; path: string }) {
  const file = useQuery({
    queryKey: keys.part(name, `proposal:${id}:${path}`),
    queryFn: () =>
      api.get<{ current: string; proposed: string; added: boolean; removed: boolean }>(
        projectPath(name, `/proposals/${id}/file?path=${encodeURIComponent(path)}`),
      ),
  })
  if (!file.data) return null
  return (
    <div className="space-y-1">
      <code className="font-mono text-xs text-muted-foreground">
        {path}
        {file.data.added ? ' (new)' : file.data.removed ? ' (removed)' : ''}
      </code>
      <FileDiff path={path} original={file.data.current} modified={file.data.proposed} />
    </div>
  )
}

/** A design proposal: what changes per diagram, current vs proposed, and its review. */
function DesignChanges({
  name,
  id,
  design,
}: {
  name: string
  id: string
  design: NonNullable<ProposalDetail['design']>
}) {
  if (design.conflict) return <p className="text-sm text-warning">{design.conflict}</p>
  return (
    <div className="space-y-5">
      {design.renderer_note && <p className="text-sm text-warning">{design.renderer_note}</p>}
      {design.diagrams.length > 0 && <ChangeLegend />}
      {design.diagrams.map((diagram) => (
        <div key={diagram.title} className="space-y-2">
          <h4 className="text-sm font-medium">{diagram.title}</h4>
          {diagram.changes.length > 0 && <ChangeList changes={diagram.changes} className="text-sm" />}
          <div className="grid gap-3 lg:grid-cols-2">
            {(['current', 'proposed'] as const).map((side) => (
              <div key={side} className="space-y-1">
                <span className="text-xs text-muted-foreground">{side}</span>
                {diagram[side] ? (
                  <Diagram diagram={diagram[side]!} height={300} />
                ) : (
                  <p className="text-xs text-muted-foreground">
                    {side === 'current' ? '(not in the current design)' : '(removed in the proposal)'}
                  </p>
                )}
              </div>
            ))}
          </div>
        </div>
      ))}
      {(design.other_changes.length > 0 || design.no_changes) && (
        <div className="text-sm">
          <h4 className="font-medium">Other changes</h4>
          <ul className="list-disc pl-5">
            {design.no_changes && <li>nothing in the model</li>}
            {design.other_changes.map((change) => (
              <li key={change}>{change}</li>
            ))}
          </ul>
        </div>
      )}
      {design.decisions.length > 0 && (
        <div className="text-sm">
          <h4 className="font-medium">Decisions</h4>
          <ul className="list-disc pl-5">
            {design.decisions.map((change) => (
              <li key={change}>{change}</li>
            ))}
          </ul>
        </div>
      )}
      {design.problems && design.problems.length > 0 && (
        <p className="text-sm text-warning">
          The proposed design has {design.problems.length} problem(s):{' '}
          {design.problems.slice(0, 5).join('; ')}
        </p>
      )}
      {design.review && (
        <div className="space-y-2">
          <h4 className="text-sm font-medium">
            Design Reviewer{design.review.rounds ? ` (after ${design.review.rounds} round(s) of fixes)` : ''}
          </h4>
          <p className="text-sm text-muted-foreground">{design.review.summary}</p>
          {design.review.reviewed_earlier_version && (
            <p className="text-xs text-muted-foreground">
              Reviewed before other changes were accepted: the findings refer to the design as it was then.
            </p>
          )}
          <Findings
            name={name}
            findings={design.review.findings}
            canFix={design.review.can_fix}
            fixReason={design.review.fix_reason}
            proposalId={id}
          />
        </div>
      )}
    </div>
  )
}
