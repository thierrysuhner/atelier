import { describe, expect, it } from 'vitest'

import { PHASE_VIEWS, stateLabel } from './phases'

describe('stateLabel', () => {
  const maintenance = PHASE_VIEWS.find((v) => v.view === 'maintenance')!
  const tests = PHASE_VIEWS.find((v) => v.view === 'tests')!

  it('names a reached P7 ongoing, not a draft (2026-12-11 night check)', () => {
    expect(stateLabel(maintenance, 'draft')).toBe('ongoing')
    expect(stateLabel(maintenance, 'none')).toBe('not started')
  })

  it('names an artefact by its state', () => {
    expect(stateLabel(tests, 'draft')).toBe('draft')
    expect(stateLabel(tests, 'approved')).toBe('approved')
  })
})
