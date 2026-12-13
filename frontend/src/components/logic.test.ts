import { describe, expect, it } from 'vitest'

import { orbStateFor } from '@/lib/orb-state'
import { beamTarget, startSucceeded, toApprove } from './approvals/items'

describe('beamTarget: the one card to act on next', () => {
  const items = [{ key: 'proposal-1' }, { key: 'approve-requirements' }]
  it('is the first card', () => expect(beamTarget(items, false, 'design')).toBe(0))
  it('is none while a job runs', () => expect(beamTarget(items, true, 'design')).toBeNull())
  it('is none without cards', () => expect(beamTarget([], false, 'design')).toBeNull())
  it('leaves it to the open questions form', () => {
    const questions = [{ key: 'requirements-questions' }, ...items]
    expect(beamTarget(questions, false, 'requirements')).toBeNull()
    expect(beamTarget(questions, false, 'design')).toBe(0)
    const design = [{ key: 'design-questions' }, ...items]
    expect(beamTarget(design, false, 'design')).toBeNull()
    expect(beamTarget(design, false, 'refinement')).toBeNull()
    expect(beamTarget(design, false, 'requirements')).toBe(0)
  })
})

describe('orbStateFor: what the running agent does', () => {
  it.each([
    ['Answering your message', 'searching'],
    ['Clarifying requirements', 'composing'],
    ['Writing the code', 'composing'],
    ['Looking at the failure', 'solving'],
    ['Running the smoke test', 'connecting'],
    ['Reviewing the design', 'weaving'],
    ['Running the tests', 'working'],
  ])('%s → %s', (label, state) => expect(orbStateFor({ label })).toBe(state))
})

describe('toApprove: which artefacts get an approve card', () => {
  const a = (artefact: string, status: string, can_approve: boolean) =>
    ({ artefact, status, approval: { can_approve } }) as unknown as Parameters<typeof toApprove>[0][number]
  const names = (list: { artefact: string }[]) => list.map((x) => x.artefact)

  it('offers an earlier artefact that is a draft again, before the current one', () => {
    // Found while using the new UI: the code changed in the tests phase and couldn't be approved.
    const artefacts = [
      a('requirements', 'approved', false),
      a('code', 'draft', true),
      a('tests', 'stale', false),
    ]
    expect(names(toApprove(artefacts, 'tests', false))).toEqual(['code'])
  })
  it('shows the earliest open one disabled when nothing can be approved', () => {
    // Found in the end-to-end check: in P7 the deployment needed a new smoke test and
    // "Waiting for you" was empty.
    const artefacts = [
      a('code', 'approved', false),
      a('tests', 'approved', false),
      a('deployment', 'stale', false),
    ]
    expect(names(toApprove(artefacts, 'maintenance', false))).toEqual(['deployment'])
    expect(names(toApprove(artefacts, 'maintenance', true))).toEqual([])
  })
  it('shows the current one disabled only when nothing else waits', () => {
    const artefacts = [a('code', 'approved', false), a('tests', 'draft', false)]
    expect(names(toApprove(artefacts, 'tests', false))).toEqual(['tests'])
    expect(names(toApprove(artefacts, 'tests', true))).toEqual([])
  })
  it('never offers a later phase or an approved or missing artefact', () => {
    const artefacts = [
      a('design', 'approved', true),
      a('code', 'draft', true),
      a('tests', 'draft', true),
      a('deployment', 'none', false),
    ]
    expect(names(toApprove(artefacts, 'code', false))).toEqual(['code'])
    expect(names(toApprove(artefacts, 'tests', false))).toEqual(['code', 'tests'])
  })
})

describe('startSucceeded: whether to open the started phase', () => {
  it('is true when the phase started', () =>
    expect(startSucceeded({ notices: [{ kind: 'success', text: 'Started the tests phase.' }] })).toBe(true))
  it('is false when it was refused', () =>
    expect(startSucceeded({ notices: [{ kind: 'error', text: 'Approve the code first.' }] })).toBe(false))
})
