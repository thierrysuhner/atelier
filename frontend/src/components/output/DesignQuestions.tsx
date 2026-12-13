import { Sparkles } from 'lucide-react'

import { NextBeam } from '@/components/approvals/ApprovalsPanel'
import { QuestionForm } from '@/components/QuestionForm'
import { Button } from '@/components/ui/button'
import { useAction, useArchitect, useJob } from '@/lib/queries'
import { useTheme } from '@/lib/theme-context'

/**
 * P2 before a design exists: the Architect's questions (R2), or starting it. The diagrams
 * follow in step 24; returns null when there's nothing of this kind to show.
 */
export function DesignQuestions({ name }: { name: string }) {
  const architect = useArchitect(name)
  const job = useJob(name)
  const action = useAction(name)
  const { theme } = useTheme()
  const running = job.data?.status === 'running'
  const data = architect.data
  if (!data || data.has_design) return null
  if (data.blocked) {
    return <p className="rounded-2xl bg-card p-6 text-sm text-muted-foreground">{data.blocked}</p>
  }
  if (data.questions.length) {
    return (
      <NextBeam active={!running} theme={theme}>
        <section aria-label="Questions" className="space-y-5 rounded-[18px] bg-card p-6">
          <div>
            <h2 className="text-lg">Questions from the Architect</h2>
            <p className="text-sm text-muted-foreground">
              Round {data.round} of at most {data.max_rounds}. Answer what you can; skip what you don’t know.
            </p>
          </div>
          <QuestionForm
            key={data.questions.map((q) => q.id).join()}
            questions={data.questions}
            disabled={running || action.isPending}
            onSubmit={(answers) => action.mutate({ path: '/design/answers', body: { answers } })}
          />
          <Button variant="ghost" disabled={running} onClick={() => action.mutate({ path: '/design/draft' })}>
            Enough questions, write the design
          </Button>
        </section>
      </NextBeam>
    )
  }
  return (
    <NextBeam active={!running} theme={theme}>
      <section className="space-y-4 rounded-[18px] bg-card p-6">
        <p className="text-muted-foreground">
          {data.rounds_done === 0
            ? 'The Architect creates the design from the approved requirements.'
            : 'Your answers are saved. Let the Architect continue.'}
        </p>
        <Button disabled={running} onClick={() => action.mutate({ path: '/design/start' })}>
          <Sparkles /> {data.rounds_done === 0 ? 'Let the Architect create the design' : 'Continue'}
        </Button>
      </section>
    </NextBeam>
  )
}
