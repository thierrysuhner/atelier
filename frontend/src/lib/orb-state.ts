import type { OrbState } from 'thinking-orbs'

import type { Job } from '@/lib/types'

/** Which orb shows what the running job does (from its label, R7). */
export function orbStateFor(job: Pick<Job, 'label'> | null | undefined): OrbState {
  const label = job?.label.toLowerCase() ?? ''
  if (/plan|propagat|consistency|reads your message|answering/.test(label)) return 'searching'
  if (/fix|failure|bug|explaining/.test(label)) return 'solving'
  if (/smoke|deploy/.test(label)) return 'connecting'
  if (/review/.test(label)) return 'weaving'
  if (/writing|designing|updating|clarifying|changing/.test(label)) return 'composing'
  if (/listening/.test(label)) return 'listening'
  return 'working'
}

/** The orb on the chat's toggle in the top bar (2026-12-13): it breathes while nothing runs,
 * and shows what the running job does, as the chat's does. */
export function toggleOrbStateFor(job: Pick<Job, 'label' | 'status'> | null | undefined): OrbState {
  return job?.status === 'running' ? orbStateFor(job) : 'breathing'
}
