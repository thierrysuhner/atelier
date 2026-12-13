/** Talking to the API (step 22): readable errors (R8), and the project's routes. */

export class ApiError extends Error {
  readonly status: number
  readonly retryable: boolean

  constructor(status: number, message: string, retryable = false) {
    super(message)
    this.status = status
    this.retryable = retryable
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, 'The environment isn’t reachable. Is it still running?', true)
  }
  const text = await response.text()
  // An answer that isn't JSON (a proxy's or the server's own "Internal Server Error") gives a
  // readable message, not a SyntaxError (review of 2026-12-13, M3).
  let data = null
  let readable = true
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      readable = false
    }
  }
  if (response.ok && !readable) {
    throw new ApiError(response.status, 'The environment’s answer couldn’t be read. Please try again.', true)
  }
  if (!response.ok) {
    // Our errors: {"detail": {"message", "retryable"}}; FastAPI's own: {"detail": "…"} or a list.
    const detail = data?.detail
    const message =
      typeof detail === 'string'
        ? detail
        : (detail?.message ??
          (Array.isArray(detail) ? detail.map((d) => d.msg).join('; ') : null) ??
          data?.message ??
          `Something went wrong (${response.status}).`)
    throw new ApiError(response.status, message, Boolean(detail?.retryable))
  }
  return data as T
}

export const api = {
  get: <T>(path: string) => request<T>('GET', path),
  post: <T>(path: string, body?: unknown) => request<T>('POST', path, body ?? {}),
  put: <T>(path: string, body: unknown) => request<T>('PUT', path, body),
  delete: <T>(path: string) => request<T>('DELETE', path),
}

/** The project's part of the API: `/api/projects/{name}…`. */
export const projectPath = (name: string, rest = '') => `/projects/${encodeURIComponent(name)}${rest}`
