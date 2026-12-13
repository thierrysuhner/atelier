import { useQuery } from '@tanstack/react-query'
import { Check, Play } from 'lucide-react'
import type { ReactNode } from 'react'
import { useNavigate } from 'react-router'

import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { api, projectPath } from '@/lib/api'
import { PHASE_VIEWS, type View } from '@/lib/phases'
import {
  keys,
  useAction,
  useArchitect,
  useArtefacts,
  useChange,
  useDrift,
  useProject,
  useRequirements,
} from '@/lib/queries'
import type { ActionAnswer, ArtefactName, ArtefactOverview } from '@/lib/types'

const VIEW_OF: Record<ArtefactName, View> = {
  requirements: 'requirements',
  design: 'design',
  code: 'code',
  tests: 'tests',
  deployment: 'deployment',
}

export interface ApprovalItem {
  key: string
  title: string
  detail?: string
  view?: View
  /** A part of the view to scroll to; its link is shown on that view too. */
  anchor?: { id: string; label: string }
  actions?: ReactNode
  /** Step 42: what was tried for this problem (the fix log), oldest first. */
  log?: string[]
}

/**
 * Which card gets the border beam: the first one, the most urgent. None while a job runs
 * (the developer can't act yet), and none here while the questions form is open in the
 * output: the form itself carries it (one beam at a time).
 */
export function beamTarget(items: Pick<ApprovalItem, 'key'>[], running: boolean, view: View): number | null {
  if (running || items.length === 0) return null
  if (items[0].key === 'requirements-questions' && view === 'requirements') return null
  if (items[0].key === 'design-questions' && (view === 'design' || view === 'refinement')) return null
  return 0
}

export function useApprovalItems(name: string): ApprovalItem[] {
  const project = useProject(name)
  const artefacts = useArtefacts(name)
  const requirements = useRequirements(name)
  const change = useChange(name)
  const drift = useDrift(name)
  const action = useAction(name)
  const navigate = useNavigate()
  const items: ApprovalItem[] = []
  const phase = project.data?.phases.current

  const questions = requirements.data?.questions ?? []
  if (questions.length) {
    items.push({
      key: 'requirements-questions',
      title: `The Requirements Analyst asks ${questions.length} question${questions.length > 1 ? 's' : ''}`,
      detail: 'Answer what you can and skip the rest; nothing is guessed (R2).',
      view: 'requirements',
    })
  }

  const architect = useArchitect(name)
  const designQuestions = architect.data?.questions ?? []
  if (designQuestions.length) {
    items.push({
      key: 'design-questions',
      title: `The Architect asks ${designQuestions.length} question${designQuestions.length > 1 ? 's' : ''}`,
      detail: 'Answer what you can and skip the rest; skipped ones get a recorded default.',
      view: 'design',
    })
  }

  for (const artefact of artefacts.data ?? []) {
    for (const proposal of artefact.proposals) {
      // Step 50 (K3): a change that loosens tests is accepted only where its warning stands.
      const weakened = proposal.weakened ?? 0
      items.push({
        key: `proposal-${proposal.id}`,
        title: proposal.label,
        detail: weakened
          ? `It weakens ${weakened} test(s) that exist now: see the warning above its diff in the Tests tab.`
          : `A proposed change to ${artefact.label}: ${proposal.files.join(', ')}`,
        view: VIEW_OF[artefact.artefact],
        actions: (
          <>
            {!weakened && (
              <Button size="sm" onClick={() => action.mutate({ path: `/proposals/${proposal.id}/accept` })}>
                <Check /> Accept
              </Button>
            )}
            <Button
              size="sm"
              variant="ghost"
              onClick={() => action.mutate({ path: `/proposals/${proposal.id}/discard` })}
            >
              Discard
            </Button>
          </>
        ),
      })
    }
  }

  // The Bug Fixer's fixes and proposed bugs (shown with the failing tests in P5): they wait
  // for Accept or Discard too (found in the end-to-end check of the new UI: only the Tests
  // view showed them, and "Waiting for you" said nothing waited).
  const tests = useQuery({
    queryKey: keys.part(name, 'tests'),
    queryFn: () => api.get<{ proposals?: BugFixerProposal[] } | null>(projectPath(name, '/tests')),
  })
  for (const task of tests.data?.proposals ?? []) {
    items.push({
      key: `proposal-${task.id}`,
      title: task.label,
      detail: task.weakened
        ? `This fix weakens ${task.weakened.tests.length} test(s): see the warning in the Tests tab.`
        : task.kind === 'fix'
          ? "The Bug Fixer's fix of a failing test: the diff and the cause are in the Tests tab."
          : 'A bug the Bug Fixer would inject to show that the tests catch it.',
      view: 'tests',
      actions: (
        <>
          {!task.weakened && (
            <Button size="sm" onClick={() => action.mutate({ path: `/tests/proposals/${task.id}/accept` })}>
              <Check /> {task.kind === 'fix' ? 'Accept the fix' : 'Inject it'}
            </Button>
          )}
          <Button
            size="sm"
            variant="ghost"
            onClick={() => action.mutate({ path: `/proposals/${task.id}/discard` })}
          >
            Discard
          </Button>
        </>
      ),
    })
  }

  // Step 42: a failing test on the escalation ladder, with its level and what was tried.
  const ladder = useQuery({
    queryKey: keys.part(name, 'fix-log'),
    queryFn: () => api.get<LadderProblem[]>(projectPath(name, '/fix-log')),
  })
  for (const problem of ladder.data ?? []) {
    items.push({
      key: `ladder-${problem.problem}`,
      title: `${problem.test} still fails: level ${problem.level} of ${problem.top}`,
      detail: `${problem.level_text.charAt(0).toUpperCase()}${problem.level_text.slice(1)}.`,
      view: 'tests',
      log: problem.attempts.map((attempt) => attempt.text),
    })
  }

  const own = artefacts.data?.find((a) => a.artefact === phase)
  if (!change.data) {
    // The drift card comes below, and it waits for the developer too.
    const othersWaiting = items.length > 0 || Boolean(drift.data?.drift)
    for (const artefact of toApprove(artefacts.data ?? [], phase, othersWaiting)) {
      items.push(approveItem(artefact, action.mutate))
    }
  }
  // The current phase's artefact says whether the next phase can start (R1).
  if (project.data?.phases.next && own?.approval.can_start && !change.data) {
    const next = PHASE_VIEWS.find((v) => v.phase === project.data!.phases.next)!
    items.push({
      key: `start-${next.view}`,
      title: `Start the ${next.label.toLowerCase()} phase`,
      detail: `${next.code}: its agent starts working right away.`,
      actions: (
        <Button
          size="sm"
          onClick={() =>
            action.mutate(
              { path: `/phases/${project.data!.phases.next}/start` },
              // The started phase opens, where its agent now works (asked for after using the
              // new UI: the page stayed on the phase just finished).
              { onSuccess: (answer) => startSucceeded(answer) && navigate(`/projects/${name}/${next.view}`) },
            )
          }
        >
          <Play /> Start {next.label.toLowerCase()}
        </Button>
      ),
    })
  }

  if (change.data) {
    items.push({
      key: 'change',
      title: `Change ${change.data.id}: ${change.data.summary}`,
      detail: `Next: ${change.data.next.text}`,
      view: 'maintenance',
    })
  }
  if (drift.data?.drift) {
    items.push({
      key: 'drift',
      title: `Drift: ${drift.data.items.length} difference(s) between design, code, and deployment`,
      detail: 'Choose for each which side is right.',
      view: 'maintenance',
    })
  }
  return items
}

interface LadderProblem {
  problem: string
  test: string
  level: number
  top: number
  level_text: string
  attempts: { agent: string; level: number; outcome: string; text: string }[]
}

interface BugFixerProposal {
  weakened?: { tests: string[] } | null
  id: string
  label: string
  kind: 'fix' | 'bug' | null
}

/** Whether "Start the … phase" started it: a refusal comes back as an error notice. */
export function startSucceeded(answer: Pick<ActionAnswer, 'notices'>): boolean {
  return !(answer.notices ?? []).some((notice) => notice.kind === 'error')
}

const PHASE_ORDER = ['requirements', 'design', 'code', 'tests', 'deployment', 'maintenance']

/**
 * The artefacts that get an approve card, earliest first: every one up to the current phase
 * that is a draft or stale and can be approved now. An earlier one comes back to draft when
 * it changes later (e.g. the code after accepting a Bug Fixer's fix in the tests phase), and
 * it has to be approved before the current one; only the current phase's card was shown, so
 * there was no way to approve it (found while using the new UI). When nothing can be approved
 * and nothing else waits, the earliest open one is shown disabled with the reason.
 */
export function toApprove<T extends Pick<ArtefactOverview, 'artefact' | 'status' | 'approval'>>(
  artefacts: T[],
  phase: string | undefined,
  othersWaiting: boolean,
): T[] {
  const current = PHASE_ORDER.indexOf(phase ?? '')
  const open = artefacts.filter(
    (a) => a.status !== 'none' && a.status !== 'approved' && PHASE_ORDER.indexOf(a.artefact) <= current,
  )
  const approvable = open.filter((a) => a.approval.can_approve)
  if (approvable.length || othersWaiting) return approvable
  // Nothing can be approved and nothing else waits: the earliest open artefact, shown
  // disabled with what it needs (found in the end-to-end check of the new UI: in P7 the
  // deployment needed a new smoke test and "Waiting for you" was empty).
  return open.slice(0, 1)
}

function approveItem(
  artefact: ArtefactOverview,
  mutate: ReturnType<typeof useAction>['mutate'],
): ApprovalItem {
  const { can_approve, approve_reason, run_first } = artefact.approval
  const run = run_first ? RUN_FIRST[run_first] : null
  const button = (
    <Button
      size="sm"
      disabled={!can_approve}
      onClick={() => mutate({ path: `/artefacts/${artefact.artefact}/approve` })}
    >
      <Check /> Approve {artefact.label}
    </Button>
  )
  return {
    key: `approve-${artefact.artefact}`,
    title: `Approve ${artefact.label}`,
    detail: can_approve ? 'Check them, then approve: the next phase builds on them (R1).' : approve_reason,
    view: VIEW_OF[artefact.artefact],
    // What blocks the deployment is often the system tests, far down its tab (found in use:
    // "changed since the system tests ran", and no way to get to them from the card).
    anchor:
      artefact.artefact === 'deployment' && !can_approve && /system test/i.test(approve_reason ?? '')
        ? { id: 'system-tests', label: 'Go to the system tests' }
        : undefined,
    actions: can_approve ? (
      button
    ) : (
      <>
        {run && (
          <Button size="sm" onClick={() => mutate({ path: run.path })}>
            <Play /> {run.label}
          </Button>
        )}
        <Tooltip>
          <TooltipTrigger asChild>
            <span>{button}</span>
          </TooltipTrigger>
          <TooltipContent>{approve_reason}</TooltipContent>
        </Tooltip>
      </>
    ),
  }
}

/**
 * Step 51 (KS2, N8): the run an approval waits for, offered on its card. The tests and the
 * smoke test ran only in their own tabs, so the card said "run it again" with nothing to
 * click there (in P7 the deployment's run sits in another tab).
 */
const RUN_FIRST = {
  tests: { path: '/tests/run', label: 'Run the tests' },
  smoke: { path: '/deployment/smoke', label: 'Run the smoke test' },
  review: { path: '/design/review', label: 'Review the design' },
} as const
