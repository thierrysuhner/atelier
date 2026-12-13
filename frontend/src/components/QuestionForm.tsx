import { type FormEvent, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import type { Question } from '@/lib/types'

export const SKIP = '__skip__'
export const OWN = '__own__'

/**
 * Turn the form's values into {question ID: answer, or null if skipped}. Typed text always
 * wins; nothing is preselected, so an untouched question counts as skipped (R2). A question
 * with several answers (KS7) sends the ticked ones and the typed text together.
 */
export function collectAnswers(
  questions: Question[],
  choices: Record<string, string | undefined>,
  texts: Record<string, string | undefined>,
  ticked: Record<string, string[] | undefined> = {},
): Record<string, string | null> {
  const answers: Record<string, string | null> = {}
  for (const question of questions) {
    const text = (texts[question.id] ?? '').trim()
    if (question.several) {
      const parts = [...(ticked[question.id] ?? []), ...(text ? [text] : [])]
      answers[question.id] = parts.length ? parts.join('; ') : null
      continue
    }
    const choice = choices[question.id]
    answers[question.id] = text ? text : !choice || choice === SKIP || choice === OWN ? null : choice
  }
  return answers
}

/** An agent's clarifying questions (the Requirements Analyst, the Architect). */
export function QuestionForm({
  questions,
  disabled,
  onSubmit,
}: {
  questions: Question[]
  disabled: boolean
  onSubmit: (answers: Record<string, string | null>) => void
}) {
  const [choices, setChoices] = useState<Record<string, string | undefined>>({})
  const [texts, setTexts] = useState<Record<string, string | undefined>>({})
  const [ticked, setTicked] = useState<Record<string, string[] | undefined>>({})

  function submit(event: FormEvent) {
    event.preventDefault()
    onSubmit(collectAnswers(questions, choices, texts, ticked))
  }

  function tick(id: string, option: string, on: boolean) {
    setTicked((t) => {
      const now = (t[id] ?? []).filter((o) => o !== option)
      return { ...t, [id]: on ? [...now, option] : now }
    })
  }

  return (
    <form onSubmit={submit} className="space-y-6">
      {questions.map((question, index) => (
        <fieldset key={question.id} className="space-y-3">
          <legend className="font-medium">
            {index + 1}. {question.question}
          </legend>
          {question.why && <p className="text-sm text-muted-foreground">Why it matters: {question.why}</p>}
          {question.several ? (
            <div className="grid gap-2" role="group" aria-label={`Answers to question ${index + 1}`}>
              <p className="text-xs text-muted-foreground">Tick all that apply; leave all empty to skip.</p>
              {(question.suggested_answers ?? []).map((option) => {
                const id = `${question.id}-${option}`
                return (
                  <div key={option} className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      id={id}
                      className="size-4 accent-primary"
                      checked={(ticked[question.id] ?? []).includes(option)}
                      onChange={(e) => tick(question.id, option, e.target.checked)}
                    />
                    <Label htmlFor={id} className="font-normal">
                      {option}
                    </Label>
                  </div>
                )
              })}
            </div>
          ) : (
            <RadioGroup
              value={choices[question.id] ?? ''}
              onValueChange={(value) => setChoices((c) => ({ ...c, [question.id]: value }))}
              aria-label={`Answer to question ${index + 1}`}
            >
              {/* One free-text field below, no "my own answer" option beside it (KS7). */}
              {[...(question.suggested_answers ?? []), SKIP].map((option) => {
                const id = `${question.id}-${option}`
                return (
                  <div key={option} className="flex items-center gap-2">
                    <RadioGroupItem value={option} id={id} />
                    <Label htmlFor={id} className="font-normal">
                      {option === SKIP ? 'Skip this question' : option}
                    </Label>
                  </div>
                )
              })}
            </RadioGroup>
          )}
          <Input
            aria-label={`Your own answer to question ${index + 1}`}
            placeholder={question.several ? 'Something else (optional) …' : 'Or type your own answer …'}
            value={texts[question.id] ?? ''}
            onChange={(e) => setTexts((t) => ({ ...t, [question.id]: e.target.value }))}
            className="bg-background"
          />
        </fieldset>
      ))}
      <Button type="submit" disabled={disabled}>
        Send answers
      </Button>
    </form>
  )
}
