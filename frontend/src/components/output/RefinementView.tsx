import { ScanSearch } from 'lucide-react'

import { Proposals } from '@/components/artefact/Proposals'
import { Findings } from '@/components/design/Findings'
import { DesignQuestions } from '@/components/output/DesignQuestions'
import { Button } from '@/components/ui/button'
import { useAction, useDesign, useJob } from '@/lib/queries'

/**
 * P3: refining the design. The Design Reviewer's findings (Fix / Ignore), the proposed
 * changes with their review, and how to ask for a change or an alternative.
 */
export function RefinementView({ name }: { name: string }) {
  const design = useDesign(name)
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  if (!design.data) return null
  if (!design.data.view) return <DesignQuestions name={name} />
  const review = design.data.review
  return (
    <div className="space-y-4">
      <Proposals name={name} artefact="design" />
      <section className="space-y-4 rounded-2xl bg-card p-5" aria-label="Design review">
        <div className="flex flex-wrap items-center gap-3">
          <div>
            <h2 className="font-medium">Design Reviewer</h2>
            <p className="text-sm text-muted-foreground">
              {review
                ? review.outdated
                  ? 'The last review is of an earlier version of the design.'
                  : review.summary
                : 'It looks for gaps and problems. Every proposed change is reviewed automatically.'}
            </p>
          </div>
          <Button
            className="ml-auto"
            variant="secondary"
            disabled={running}
            onClick={() => action.mutate({ path: '/design/review' })}
          >
            <ScanSearch /> Review design
          </Button>
        </div>
        {review && (
          <Findings
            name={name}
            findings={review.findings}
            canFix={review.can_fix}
            fixReason={review.fix_reason}
          />
        )}
      </section>
      <p className="rounded-2xl bg-card p-5 text-sm text-muted-foreground">
        To change the design, comment on a diagram in the chat (pick an element in P2 first), point out a
        problem, or ask for an alternative (“Show an alternative to …”). The Architect’s answer comes back
        here as a proposal, drawn next to the current design and checked by the Design Reviewer.
      </p>
    </div>
  )
}
