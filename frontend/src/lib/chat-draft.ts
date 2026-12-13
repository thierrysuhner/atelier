/**
 * Puts text into the chat field, unsent, from anywhere (a recorded session's "Report a
 * bug"): the developer completes and sends it (R1).
 */
const EVENT = 'se-env-chat-draft'

/**
 * `hint`: the end of the text that only says what to write ("what went wrong"). It is
 * selected in the field, so typing replaces it (KS5: typed text was added after it).
 */
export interface ChatDraft {
  text: string
  hint?: string
}

export function draftInChat(text: string, hint?: string) {
  window.dispatchEvent(new CustomEvent<ChatDraft>(EVENT, { detail: { text, hint } }))
}

export function onChatDraft(handler: (draft: ChatDraft) => void): () => void {
  const listener = (event: Event) => handler((event as CustomEvent<ChatDraft>).detail)
  window.addEventListener(EVENT, listener)
  return () => window.removeEventListener(EVENT, listener)
}

/** The field's text with the draft added, and what to select in it (the hint, or nothing). */
export function withDraft(current: string, draft: ChatDraft): { text: string; select: [number, number] } {
  const full = draft.hint ? `${draft.text}${draft.hint}` : draft.text
  const text = current.trim() ? `${current.trimEnd()}\n${full}` : full
  const end = text.length
  return { text, select: draft.hint ? [end - draft.hint.length, end] : [end, end] }
}

/** "@S3#10-14", or "@S3#12" for one step. */
export function reference(session: string, steps: number[]): string {
  if (!steps.length) return `@${session}`
  const sorted = [...steps].sort((a, b) => a - b)
  const first = sorted[0]
  const last = sorted[sorted.length - 1]
  return first === last ? `@${session}#${first}` : `@${session}#${first}-${last}`
}
