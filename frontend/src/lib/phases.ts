import type { ArtefactName, PhaseName, ProjectSummary, Status } from './types'

/** The seven phases of the PDF (P1–P7) as the views on top, and Trace next to them. */
export type View =
  'requirements' | 'design' | 'refinement' | 'code' | 'tests' | 'deployment' | 'maintenance' | 'trace'

export interface PhaseView {
  view: View
  code: string // P1 … P7
  label: string
  artefact: ArtefactName | null // whose state the bar shows
  phase: PhaseName | null // the environment's phase it belongs to
  title: string
}

export const PHASE_VIEWS: PhaseView[] = [
  {
    view: 'requirements',
    code: 'P1',
    label: 'Requirements',
    artefact: 'requirements',
    phase: 'requirements',
    title: 'Requirements',
  },
  { view: 'design', code: 'P2', label: 'Design', artefact: 'design', phase: 'design', title: 'Design' },
  // P2 and P3 show the same design: P3 with the review, proposals, and alternatives.
  {
    view: 'refinement',
    code: 'P3',
    label: 'Refinement',
    artefact: 'design',
    phase: 'design',
    title: 'Design refinement',
  },
  { view: 'code', code: 'P4', label: 'Code', artefact: 'code', phase: 'code', title: 'Code' },
  { view: 'tests', code: 'P5', label: 'Tests', artefact: 'tests', phase: 'tests', title: 'Tests' },
  {
    view: 'deployment',
    code: 'P6',
    label: 'Deployment',
    artefact: 'deployment',
    phase: 'deployment',
    title: 'Deployment',
  },
  {
    view: 'maintenance',
    code: 'P7',
    label: 'Maintenance',
    artefact: null,
    phase: 'maintenance',
    title: 'Maintenance',
  },
]

export const TRACE_VIEW: PhaseView = {
  view: 'trace',
  code: '',
  label: 'Trace',
  artefact: null,
  phase: null,
  title: 'Trace',
}

export const VIEWS: Record<View, PhaseView> = Object.fromEntries(
  [...PHASE_VIEWS, TRACE_VIEW].map((v) => [v.view, v]),
) as Record<View, PhaseView>

export function isView(value: string | undefined): value is View {
  return Boolean(value && value in VIEWS)
}

/** The view of the project's current phase (P2 for the design phase). */
export function currentView(project: ProjectSummary): View {
  return project.phases.current === 'maintenance' ? 'maintenance' : project.phases.current
}

export type PhaseState = Status | 'current'

/** What the phase bar shows for a view: the artefact's state, or for P7 whether it's reached. */
export function stateOf(view: PhaseView, project: ProjectSummary): Status {
  if (view.artefact) return project.phases.artefacts[view.artefact]
  if (view.view === 'maintenance') return project.phases.current === 'maintenance' ? 'draft' : 'none'
  return 'none'
}

export const STATUS_LABEL: Record<Status, string> = {
  none: 'not started',
  draft: 'draft',
  approved: 'approved',
  stale: 'stale',
}

/** The state in words. P7 has no artefact: once reached it is ongoing, not a draft (found in
 * the 2026-12-11 night check: "P7 Maintenance: draft" after a finished change). */
export function stateLabel(view: PhaseView, status: Status): string {
  return view.view === 'maintenance' && status === 'draft' ? 'ongoing' : STATUS_LABEL[status]
}
