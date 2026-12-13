import { describe, expect, it } from 'vitest'

import { orbStateFor, toggleOrbStateFor } from './orb-state'

describe("the orb on the chat's toggle (2026-12-13)", () => {
  it('breathes while nothing runs, and shows the running job as the chat does', () => {
    expect(toggleOrbStateFor(null)).toBe('breathing')
    expect(toggleOrbStateFor({ label: 'Planning the change', status: 'done' })).toBe('breathing')
    const running = { label: 'Planning the change', status: 'running' as const }
    expect(toggleOrbStateFor(running)).toBe(orbStateFor(running))
    expect(toggleOrbStateFor(running)).toBe('searching')
  })
})
