import { afterEach, describe, expect, it, vi } from 'vitest'

import { api, ApiError } from './api'

function answer(status: number, body: string) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(body, { status })),
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('request (review of 2026-12-13, M3)', () => {
  it('turns an answer that isn’t JSON into a readable error', async () => {
    answer(500, 'Internal Server Error')
    const error = await api.get('/x').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).message).toBe('Something went wrong (500).')
    expect((error as ApiError).status).toBe(500)
  })

  it('still reads our own errors', async () => {
    answer(409, JSON.stringify({ detail: { message: 'Please wait.', retryable: true } }))
    const error = (await api.get('/x').catch((e: unknown) => e)) as ApiError
    expect([error.message, error.retryable]).toEqual(['Please wait.', true])
  })

  it('says so when a successful answer can’t be read', async () => {
    answer(200, '<html>')
    const error = (await api.get('/x').catch((e: unknown) => e)) as ApiError
    expect(error.message).toContain('couldn’t be read')
  })
})
