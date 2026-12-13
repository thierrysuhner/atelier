import type { DesignProblem } from '@/lib/types'

/** A check's result: a green chip, or its problems (blocking) and warnings. */
export function Problems({
  problems,
  none,
  title,
  hint,
}: {
  problems: Pick<DesignProblem, 'message' | 'blocking'>[]
  none: string
  title: string
  hint?: string
}) {
  if (!problems.length) return <p className="chip-glass text-success">{none}</p>
  const blocking = problems.filter((p) => p.blocking).length
  return (
    <details className="rounded-2xl bg-card p-5" open={blocking > 0}>
      <summary className="cursor-pointer text-sm">
        {title}: {blocking} problem(s), {problems.length - blocking} warning(s)
      </summary>
      {hint && blocking > 0 && <p className="mt-2 text-xs text-muted-foreground">{hint}</p>}
      <ul className="mt-3 space-y-1.5 text-sm">
        {problems.map((problem, index) => (
          <li key={index} className={problem.blocking ? 'text-destructive' : 'text-warning'}>
            {problem.message}
          </li>
        ))}
      </ul>
    </details>
  )
}
