/** The API's answers (app/api, step 22), as far as the UI reads them. */

export type ArtefactName = 'requirements' | 'design' | 'code' | 'tests' | 'deployment'
export type PhaseName = ArtefactName | 'maintenance'
export type Status = 'none' | 'draft' | 'approved' | 'stale'

export interface Notice {
  kind: 'success' | 'info' | 'warning' | 'error'
  text: string
}

export interface Job {
  id: string
  label: string
  status: 'running' | 'done' | 'failed'
  progress: string
  error: string | null
  started: string
  finished: string | null
}

/** The answer to an action: what to tell the developer, and the job it started. */
export interface ActionAnswer {
  notices: Notice[]
  job: Job | null
  [extra: string]: unknown
}

export interface ProjectSummary {
  name: string
  description: string
  phases: {
    current: PhaseName
    artefacts: Record<ArtefactName, Status>
    next: PhaseName | null
    next_blocked: string | null
  }
  cost: { spent_usd: number; message: string }
  /** Step 40: what each phase cost and how long the models took (from the usage log). */
  phase_usage?: Partial<Record<PhaseName, PhaseUsage>>
  change: string | null
}

export interface PhaseUsage {
  cost_usd: number
  seconds: number
  calls: number
}

export interface Approval {
  can_approve: boolean
  approve_reason: string
  next_phase: PhaseName | null
  can_start: boolean
  start_reason: string
  /** Step 51: the run it needs before it can be approved; the approve card offers it. */
  run_first?: 'tests' | 'smoke' | 'review' | null
}

export interface ArtefactOverview {
  artefact: ArtefactName
  label: string
  status: Status
  files: string[]
  editable: string[]
  /** Step 51 (N3): files a hand edit may delete (not requirements.yaml, design.json …). */
  deletable: string[]
  not_text: number
  example_path: string
  created_by: string
  /** weakened (step 50): how many existing tests a tests proposal loosens. */
  proposals: { id: string; label: string; files: string[]; weakened?: number }[]
  approval: Approval
  busy: boolean
}

export interface ChatMessage {
  role: 'developer' | 'assistant' | 'system'
  text: string
  agent: string | null
  context: { tab?: string; element?: string }
  time: string
}

export interface Question {
  id: string
  question: string
  why?: string | null
  suggested_answers?: string[]
  /** Step 51 (KS7): independent facts, ticked as checkboxes (any of them). */
  several?: boolean
  round: number
}

export interface RequirementRow {
  id: string
  title: string
  type: 'functional' | 'non-functional'
  priority: 'must' | 'should' | 'could'
  description: string
}

export interface RequirementsState {
  has_requirements: boolean
  rounds_done: number
  max_rounds: number
  questions: Question[]
  round: number
  open_questions: string[]
  problems: { element: string; message: string; blocking: boolean }[]
  rows: RequirementRow[]
  can_review: boolean
  review: RequirementsReview | null
  conflicts: RequirementsConflict[]
  findings_review: RequirementsFindings | null
}

/** Step 62: the Requirements Reviewer's findings, like a PR review (Fix / Ignore). */
export interface RequirementsFindings {
  summary: string
  findings: import('@/components/design/Findings').Finding[]
  outdated: boolean
  can_fix: boolean
  fix_reason: string
}

/** Step 36: the analyst's review for conflicts and overlaps (a warning, never a block). */
export interface RequirementsReview {
  time: string
  current: boolean
  summary: string
  findings: { kind: 'conflict' | 'overlap'; ids: string[]; reason: string }[]
}

/** What is found in the current requirements (2026-12-11): each can be resolved by a button. */
export interface RequirementsConflict {
  key: string
  kind: 'conflict' | 'overlap'
  ids: string[]
  reason: string
  source: 'check' | 'review'
}

export interface ChangeState {
  id: string
  summary: string
  status: string
  progress: string
  next: { kind: string; text: string }
}

export interface DriftState {
  drift: boolean
  items: { key: string; message: string }[]
}

export interface ArchitectState {
  has_design: boolean
  blocked: string | null
  rounds_done: number
  max_rounds: number
  questions: Question[]
  round: number
}

export interface DesignProblem {
  element: string
  message: string
  blocking: boolean
}

export interface DesignKind {
  kind: string
  label: string
  empty: string
  elements: { id: string; label: string }[]
  diagrams: (import('@/components/design/Diagram').RenderedDiagram & { problems: DesignProblem[] })[]
}

/** Step 37: the design's API contract (design/openapi.yaml is generated from it). */
export interface Endpoint {
  id: string
  method: string
  path: string
  summary: string
  request: { name: string; type: string | null }[]
  response: string
  errors: string[]
  component: string
  use_case_ids: string[]
  handler: string
}

export interface ApiContract {
  offers_http: boolean
  endpoints: Endpoint[]
  openapi: string | null
  note: string | null
}

export interface DesignResponse {
  architect: ArchitectState
  view: {
    language_note: string | null
    problems: DesignProblem[]
    highlight: string | null
    renderer_note: string | null
    kinds: DesignKind[]
    decisions: { id: string; label: string }[]
    decisions_markdown: string | null
    model: Record<string, unknown>
    api: ApiContract
  } | null
  review: {
    summary: string
    findings: import('@/components/design/Findings').Finding[]
    outdated: boolean
    can_fix: boolean
    fix_reason: string
  } | null
}
