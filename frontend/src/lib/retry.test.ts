import { describe, expect, it, vi } from 'vitest'

import { importWithRetry } from './retry'

describe('importWithRetry', () => {
  it('tries again after a failed load (CI: the network changed while Monaco loaded)', async () => {
    const load = vi
      .fn()
      .mockRejectedValueOnce(new TypeError('Failed to fetch dynamically imported module'))
      .mockResolvedValueOnce({ CodeEditor: 'editor' })
    await expect(importWithRetry(load, 3, 1)).resolves.toEqual({ CodeEditor: 'editor' })
    expect(load).toHaveBeenCalledTimes(2)
  })

  it('gives up after the last try with the last error', async () => {
    const load = vi.fn().mockRejectedValue(new TypeError('offline'))
    await expect(importWithRetry(load, 3, 1)).rejects.toThrow('offline')
    expect(load).toHaveBeenCalledTimes(3)
  })
})
