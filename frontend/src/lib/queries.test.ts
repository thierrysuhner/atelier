import { QueryClient } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { goneKey, jobEnded, markGone, stillThere, keys, reloadWhenJobEnds } from './queries'
import type { Job } from './types'

const job = (id: string, status: Job['status']): Job => ({
  id,
  label: 'Running the tests',
  status,
  progress: '',
  error: null,
  started: '2026-12-09T14:00:00+00:00',
  finished: status === 'running' ? null : '2026-12-09T14:00:01+00:00',
})

describe('jobEnded (step 51, KS2)', () => {
  it('sees a job that went from running to finished', () => {
    expect(jobEnded(job('a', 'running'), job('a', 'done'))).toBe(true)
    expect(jobEnded(job('a', 'running'), job('a', 'failed'))).toBe(true)
  })

  it('sees a short job that was only seen finished', () => {
    expect(jobEnded(job('a', 'done'), job('b', 'done'))).toBe(true)
    expect(jobEnded(null, job('b', 'done'))).toBe(true)
  })

  it('stays quiet when the page opens, while it runs, and when it is dismissed', () => {
    expect(jobEnded(undefined, job('a', 'done'))).toBe(false)
    expect(jobEnded(job('a', 'running'), job('a', 'running'))).toBe(false)
    expect(jobEnded(job('a', 'done'), job('a', 'done'))).toBe(false)
    expect(jobEnded(job('a', 'done'), null)).toBe(false)
  })
})

describe('reloadWhenJobEnds', () => {
  afterEach(() => vi.useRealTimers())

  it('reloads the project once when the job ends, not while it runs', () => {
    vi.useFakeTimers()
    const client = new QueryClient()
    client.setQueryData(keys.part('p', 'job'), job('a', 'done'))
    const invalidate = vi.spyOn(client, 'invalidateQueries').mockResolvedValue()
    const stop = reloadWhenJobEnds(client, 'p')

    client.setQueryData(keys.part('p', 'job'), job('b', 'running'))
    client.setQueryData(keys.part('p', 'other'), 1)
    vi.runAllTimers()
    expect(invalidate).not.toHaveBeenCalled()

    client.setQueryData(keys.part('p', 'job'), job('b', 'done'))
    vi.runAllTimers()
    expect(invalidate).toHaveBeenCalledTimes(1)
    expect(invalidate).toHaveBeenCalledWith(expect.objectContaining({ queryKey: keys.project('p') }))

    // A job that started and ended between two live updates.
    client.setQueryData(keys.part('p', 'job'), job('c', 'done'))
    vi.runAllTimers()
    expect(invalidate).toHaveBeenCalledTimes(2)

    stop()
    client.setQueryData(keys.part('p', 'job'), job('d', 'done'))
    vi.runAllTimers()
    expect(invalidate).toHaveBeenCalledTimes(2)
  })
})

describe('goneKey (step 51, N8)', () => {
  it('names what an accept, a discard or a delete removes', () => {
    expect(goneKey('post', '/proposals/3c4b2ec3/accept')).toBe('proposal:3c4b2ec3')
    expect(goneKey('post', '/proposals/3c4b2ec3/discard')).toBe('proposal:3c4b2ec3')
    expect(goneKey('post', '/tests/proposals/ab12/accept')).toBe('proposal:ab12')
    expect(goneKey('delete', '/artefacts/deployment/files?path=deploy%2Fconfig.example')).toBe(
      'file:deploy/config.example',
    )
    expect(goneKey('put', '/artefacts/code/files?path=src%2Fa.py')).toBeNull()
    expect(goneKey('post', '/artefacts/tests/approve')).toBeNull()
  })
})

describe('stillThere (step 51, N8)', () => {
  it('leaves out what an action removed, for a few seconds', () => {
    markGone('proposal:ab12', 1000)
    expect(stillThere(['project', 'demo', 'proposal:ab12'], 2000)).toBe(false)
    expect(stillThere(['project', 'demo', 'proposal:ab12:src/a.py'], 2000)).toBe(false)
    expect(stillThere(['project', 'demo', 'proposal:ab123'], 2000)).toBe(true)
    expect(stillThere(['project', 'demo', 'artefacts'], 2000)).toBe(true)
    expect(stillThere(['project', 'demo', 'proposal:ab12'], 60_000)).toBe(true)
  })
})
