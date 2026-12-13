/** Server data with TanStack Query, kept current by the project's event stream. */

import {
  QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query'
import { useEffect } from 'react'
import { toast } from 'sonner'

import { ApiError, api, projectPath } from './api'
import type {
  ActionAnswer,
  ArchitectState,
  ArtefactOverview,
  ChangeState,
  ChatMessage,
  DesignResponse,
  DriftState,
  Job,
  Notice,
  ProjectSummary,
  RequirementsState,
} from './types'

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
      refetchOnWindowFocus: false,
    },
  },
})

export const keys = {
  projects: ['projects'] as const,
  project: (name: string) => ['project', name] as const,
  part: (name: string, part: string) => ['project', name, part] as const,
}

function useProjectQuery<T>(name: string | undefined, part: string, path: string) {
  return useQuery<T, ApiError>({
    queryKey: keys.part(name ?? '', part),
    queryFn: () => api.get<T>(projectPath(name!, path)),
    enabled: Boolean(name),
  })
}

export const useProjects = () =>
  useQuery<string[], ApiError>({ queryKey: keys.projects, queryFn: () => api.get('/projects') })

export const useProject = (name?: string): UseQueryResult<ProjectSummary, ApiError> =>
  useProjectQuery<ProjectSummary>(name, 'summary', '')
export const useArtefacts = (name?: string) =>
  useProjectQuery<ArtefactOverview[]>(name, 'artefacts', '/artefacts')
export const useChat = (name?: string) => useProjectQuery<ChatMessage[]>(name, 'chat', '/chat')
/** How often a running job is asked for, besides the live updates (KS2: if they stall). */
export const JOB_POLL_MS = 5000

export const useJob = (name?: string) =>
  useQuery<Job | null, ApiError>({
    queryKey: keys.part(name ?? '', 'job'),
    queryFn: () => api.get<Job | null>(projectPath(name!, '/job')),
    enabled: Boolean(name),
    refetchInterval: (query) => (query.state.data?.status === 'running' ? JOB_POLL_MS : false),
  })
export const useRequirements = (name?: string) =>
  useProjectQuery<RequirementsState>(name, 'requirements', '/requirements')
export const useChange = (name?: string) => useProjectQuery<ChangeState | null>(name, 'change', '/change')
export const useDrift = (name?: string) => useProjectQuery<DriftState>(name, 'drift', '/drift')
/** The design view: the Architect's state, the diagrams (with a highlighted element), the review. */
export const useDesign = (name?: string, highlight?: string | null) =>
  useQuery<DesignResponse, ApiError>({
    queryKey: [...keys.part(name ?? '', 'design'), highlight ?? ''],
    queryFn: () =>
      api.get<DesignResponse>(
        projectPath(name!, `/design${highlight ? `?highlight=${encodeURIComponent(highlight)}` : ''}`),
      ),
    enabled: Boolean(name),
  })

/** The Architect's state (its questions). */
export const useArchitect = (name?: string) =>
  useQuery<ArchitectState, ApiError>({
    queryKey: keys.part(name ?? '', 'architect'),
    queryFn: async () =>
      (await api.get<{ architect: ArchitectState }>(projectPath(name!, '/design'))).architect,
    enabled: Boolean(name),
  })
export const useRequirementsDocument = (name?: string) =>
  useProjectQuery<{ markdown: string | null; path: string }>(
    name,
    'requirements-document',
    '/requirements/document',
  )
/** A project file's text; `optional`: one that may not exist yet answers with text null. */
export const useFile = (name: string | undefined, path: string | undefined, optional = false) =>
  useQuery<{ path: string; text: string | null }, ApiError>({
    queryKey: keys.part(name ?? '', `file:${path}`),
    queryFn: () =>
      api.get(
        projectPath(name!, `/files?path=${encodeURIComponent(path!)}${optional ? '&optional=true' : ''}`),
      ),
    enabled: Boolean(name && path),
  })

/**
 * Whether a job ended between two looks at it (step 51, KS2). Before: undefined when nothing
 * was loaded yet (the page just opened: nothing to reload), null when no job was shown.
 * A job that started and ended between two looks counts too: the live updates are checked
 * once a second, and a short job was seen only finished, so the panels kept the old result.
 */
export function jobEnded(before: Job | null | undefined, after: Job | null | undefined): boolean {
  if (before === undefined || !after || after.status === 'running') return false
  if (before === null) return true
  return before.id !== after.id || before.status === 'running'
}

/**
 * Reloads everything shown when the project's job ends, however the news came: a live
 * update, the answer to an action, or the job polled while it runs. Returns the unsubscribe.
 */
export function reloadWhenJobEnds(client: QueryClient, name: string): () => void {
  const key = JSON.stringify(keys.part(name, 'job'))
  let before = client.getQueryData<Job | null>(keys.part(name, 'job'))
  return client.getQueryCache().subscribe((event) => {
    if (event.type !== 'updated' || JSON.stringify(event.query.queryKey) !== key) return
    const after = event.query.state.data as Job | null | undefined
    if (after === before) return
    const ended = jobEnded(before, after)
    before = after
    // Not inside the cache's own notification: the reload starts right after it.
    if (ended) setTimeout(() => void reloadProject(client, name), 0)
  })
}

/**
 * Live updates (Server-Sent Events): the job's progress goes straight into the cache;
 * when the job finishes or anything in the project changed, everything shown is reloaded.
 */
export function useProjectEvents(name?: string) {
  const client = useQueryClient()
  useEffect(() => {
    if (!name) return
    const unsubscribe = reloadWhenJobEnds(client, name)
    const source = new EventSource(`/api${projectPath(name, '/events')}`)
    // KS2: after a lost connection (the browser reconnects by itself) the first `changed`
    // says nothing about what changed meanwhile, so everything is reloaded once.
    let dropped = false
    source.addEventListener('error', () => {
      dropped = true
    })
    source.addEventListener('open', () => {
      if (dropped) void reloadProject(client, name)
      dropped = false
    })
    source.addEventListener('job', (event) => {
      const job = JSON.parse((event as MessageEvent).data) as Job | null
      client.setQueryData(keys.part(name, 'job'), job)
    })
    // Step 40: the feed grew (a tool call, a check): only the feed and the costs reload.
    source.addEventListener('activity', () => {
      void client.invalidateQueries({ queryKey: keys.part(name, 'activity') })
      void client.invalidateQueries({ queryKey: keys.project(name), exact: true })
    })
    source.addEventListener('changed', (event) => {
      const data = JSON.parse((event as MessageEvent).data) as { first: boolean }
      if (!data.first) void reloadProject(client, name)
    })
    return () => {
      source.close()
      unsubscribe()
    }
  }, [name, client])
}

export function showNotices(notices: Notice[]) {
  for (const notice of notices) {
    const show = { success: toast.success, info: toast.info, warning: toast.warning, error: toast.error }
    show[notice.kind](notice.text)
  }
}

/**
 * What an action removes (N8): the proposal it accepts or discards, the file it deletes. Its
 * own data isn't loaded again, it's gone: reloading it while its card or editor was still
 * shown gave a 404 in the console each time. The answer is the start of its query key.
 */
export function goneKey(method: 'post' | 'put' | 'delete', path: string): string | null {
  const proposal = /^(?:\/tests)?\/proposals\/([^/]+)\/(?:accept|discard)$/.exec(path)?.[1]
  if (proposal) return `proposal:${proposal}`
  const file = /^\/artefacts\/[^/]+\/files\?path=(.+)$/.exec(path)?.[1]
  return method === 'delete' && file ? `file:${decodeURIComponent(file)}` : null
}

/**
 * How long what an action removed stays out of reloads: long enough for its card or editor
 * to go. The event stream's reload could come first (the 404s came back that way).
 */
const GONE_MS = 10_000
const goneUntil = new Map<string, number>()

export function markGone(key: string, now = Date.now()): void {
  goneUntil.set(key, now + GONE_MS)
}

/** Whether a query's data can still be on the server (not removed in the last seconds). */
export function stillThere(key: readonly unknown[], now = Date.now()): boolean {
  const part = key[2]
  if (typeof part !== 'string') return true
  for (const [gone, until] of goneUntil) {
    if (until < now) goneUntil.delete(gone)
    else if (part === gone || part.startsWith(`${gone}:`)) return false
  }
  return true
}

/** The project's data loaded again, except what an action just removed (N8). */
export function reloadProject(client: QueryClient, name: string): Promise<void> {
  return client.invalidateQueries({
    queryKey: keys.project(name),
    predicate: (query) => stillThere(query.queryKey),
  })
}

/** An action (POST, PUT, DELETE): its notices as toasts, the project reloaded afterwards. */
export function useAction(name?: string) {
  const client = useQueryClient()
  return useMutation<
    ActionAnswer,
    ApiError,
    { method?: 'post' | 'put' | 'delete'; path: string; body?: unknown }
  >({
    mutationFn: ({ method = 'post', path, body }) =>
      method === 'delete'
        ? api.delete<ActionAnswer>(projectPath(name!, path))
        : api[method]<ActionAnswer>(projectPath(name!, path), body),
    onSuccess: (answer) => {
      showNotices(answer.notices ?? [])
      if (name && answer.job) client.setQueryData(keys.part(name, 'job'), answer.job)
    },
    onError: (error) => toast.error(error.message),
    onSettled: (_answer, error, { method = 'post', path }) => {
      if (!name) return
      const gone = goneKey(method, path)
      if (gone && !error) markGone(gone)
      void reloadProject(client, name)
    },
  })
}
