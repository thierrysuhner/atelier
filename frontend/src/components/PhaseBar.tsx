import { Check, CircleDashed, GitBranch, PenLine, TriangleAlert } from 'lucide-react'
import { NavLink } from 'react-router'

import { cn } from '@/lib/utils'
import { currentView, PHASE_VIEWS, stateLabel, stateOf, TRACE_VIEW, type View } from '@/lib/phases'
import type { PhaseUsage, ProjectSummary, Status } from '@/lib/types'

const ICONS: Record<Status, typeof Check> = {
  none: CircleDashed,
  draft: PenLine,
  approved: Check,
  stale: TriangleAlert,
}

/** "$0.04" and "$0.04, 12 model call(s), the models took 3 min": a phase's cost (step 40). */
function phaseCost(usage: PhaseUsage | undefined): { short: string; long: string } | null {
  if (!usage || !usage.calls) return null
  const cost = `$${usage.cost_usd.toFixed(usage.cost_usd < 0.01 ? 4 : 2)}`
  const time = usage.seconds < 60 ? `${Math.round(usage.seconds)} s` : `${Math.round(usage.seconds / 60)} min`
  return { short: cost, long: `${cost}, ${usage.calls} model call(s), the models took ${time}` }
}

/**
 * The seven phases with their state; the current phase is marked, the open one filled. They
 * stand in the project's top bar (Workspace), which places them with `className`.
 */
export function PhaseBar({
  name,
  view,
  project,
  className,
}: {
  name: string
  view: View
  project: ProjectSummary
  className?: string
}) {
  const current = currentView(project)
  return (
    <nav aria-label="Phases" className={cn('flex flex-wrap items-center gap-1.5', className)}>
      {PHASE_VIEWS.map((phase) => {
        const status = stateOf(phase, project)
        const Icon = ICONS[status]
        const isCurrent = phase.view === current || (phase.view === 'refinement' && current === 'design')
        // P2 and P3 are one phase: its cost is shown once, on P2.
        const spent =
          phase.phase && phase.view !== 'refinement' ? phaseCost(project.phase_usage?.[phase.phase]) : null
        const both = phase.view === 'design' ? ' (design and refinement)' : ''
        return (
          <NavLink
            key={phase.view}
            to={`/projects/${name}/${phase.view}`}
            aria-current={phase.view === view ? 'page' : undefined}
            title={`${phase.code} ${phase.label}: ${stateLabel(phase, status)}${isCurrent ? ' (current phase)' : ''}${spent ? `; ${spent.long}${both}` : ''}`}
            className={cn(
              'group flex items-center gap-2 rounded-full px-3.5 py-1.5 text-sm transition',
              phase.view === view
                ? 'bg-primary text-primary-foreground'
                : 'bg-card text-foreground hover:bg-accent',
            )}
          >
            <span className="font-mono text-[11px] opacity-60">{phase.code}</span>
            {phase.label}
            <Icon
              className={cn(
                'size-3.5',
                status === 'approved' && 'text-success',
                status === 'stale' && 'text-warning',
                phase.view === view && 'text-current',
              )}
              aria-label={stateLabel(phase, status)}
            />
            {isCurrent && <span className="size-1.5 rounded-full bg-brand" aria-label="current phase" />}
            {spent && (
              <span
                className="font-mono text-[11px] tabular-nums opacity-60"
                aria-label={`cost: ${spent.long}`}
              >
                {spent.short}
              </span>
            )}
          </NavLink>
        )
      })}
      <span className="mx-1 h-5 w-px bg-border" />
      <NavLink
        to={`/projects/${name}/trace`}
        aria-current={view === 'trace' ? 'page' : undefined}
        className={cn(
          'flex items-center gap-2 rounded-full px-3.5 py-1.5 text-sm transition',
          view === 'trace' ? 'bg-primary text-primary-foreground' : 'hover:bg-accent',
        )}
      >
        <GitBranch className="size-3.5" /> {TRACE_VIEW.label}
      </NavLink>
    </nav>
  )
}
