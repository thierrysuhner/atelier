import { describe, expect, it } from 'vitest'

import { reference, withDraft } from './chat-draft'

describe('withDraft (step 51, KS5)', () => {
  it('selects the hint, so typing replaces it instead of adding to it', () => {
    const next = withDraft('', { text: 'Bug: @S1 — ', hint: 'what went wrong' })
    expect(next.text).toBe('Bug: @S1 — what went wrong')
    expect(next.text.slice(...next.select)).toBe('what went wrong')
  })

  it('adds the draft on a new line after what is typed, and puts the cursor at the end', () => {
    const next = withDraft('The score  ', { text: 'Bug: @S2#3-5' })
    expect(next.text).toBe('The score\nBug: @S2#3-5')
    expect(next.select).toEqual([next.text.length, next.text.length])
  })
})

describe('reference', () => {
  it('names the steps', () => {
    expect(reference('S1', [])).toBe('@S1')
    expect(reference('S1', [14, 10, 12])).toBe('@S1#10-14')
  })
})
