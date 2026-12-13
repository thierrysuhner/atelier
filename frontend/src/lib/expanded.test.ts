import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useExpanded } from './expanded'

describe('useExpanded', () => {
  beforeEach(() => {
    vi.stubGlobal('requestAnimationFrame', (run: FrameRequestCallback) => {
      run(0)
      return 0
    })
  })
  afterEach(() => vi.unstubAllGlobals())

  it('fits the picture again after Escape, as after the button (review of PR #16)', () => {
    const after = vi.fn()
    const { result } = renderHook(() => useExpanded(after))
    act(() => result.current[1](true))
    expect(result.current[0]).toBe(true)
    expect(after).toHaveBeenCalledTimes(1)

    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    })
    expect(result.current[0]).toBe(false)
    expect(after).toHaveBeenCalledTimes(2)
  })
})
