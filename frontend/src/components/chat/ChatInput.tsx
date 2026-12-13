import { useQuery } from '@tanstack/react-query'
import { ArrowUp } from 'lucide-react'
import { type KeyboardEvent, useEffect, useRef, useState } from 'react'

import { VoiceButton } from '@/components/chat/VoiceButton'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { api, projectPath } from '@/lib/api'
import { onChatDraft, withDraft } from '@/lib/chat-draft'
import type { View } from '@/lib/phases'
import { keys, useAction } from '@/lib/queries'

/**
 * The message field. Never disabled: while a job runs the API refuses the message (R12)
 * and it stays in the field to send again (a disabled field silently drops what's typed).
 * Dictated text lands here too, unsent, for the developer to check (R1).
 */
export function ChatInput({ name, view, element }: { name: string; view: View; element: string | null }) {
  const [text, setText] = useState('')
  const send = useAction(name)
  const field = useRef<HTMLTextAreaElement>(null)
  const sessions = useQuery({
    queryKey: keys.part(name, 'sessions'),
    queryFn: () => api.get<{ id: string; steps: number }[]>(projectPath(name, '/sessions')),
    staleTime: 5000,
  })
  // Typing "@" or "@S…" at the end offers the recorded sessions (step 27).
  const partial = /(?:^|\s)@(S\d*)?$/i.exec(text)
  const suggestions = partial
    ? (sessions.data ?? [])
        .filter((s) => s.id.toLowerCase().startsWith((partial[1] ?? '').toLowerCase()))
        .slice(0, 5)
    : []
  const complete = (id: string) => {
    setText((current) => current.replace(/@(S\d*)?$/i, `@${id} `))
    field.current?.focus()
  }

  // "Report a bug" on a recorded session: the reference lands here, unsent (R1).
  useEffect(
    () =>
      onChatDraft((draft) => {
        const element = field.current
        const next = withDraft(element?.value ?? '', draft)
        setText(next.text)
        requestAnimationFrame(() => {
          if (!field.current) return
          field.current.focus()
          field.current.setSelectionRange(...next.select)
        })
      }),
    [],
  )

  function submit() {
    const message = text.trim()
    if (!message || send.isPending) return
    send.mutate({ path: '/chat', body: { text: message, view, element } }, { onSuccess: () => setText('') })
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      submit()
    }
  }

  return (
    <div className="space-y-1.5">
      {suggestions.length > 0 && (
        <div
          className="flex flex-wrap items-center gap-1.5 text-xs"
          aria-label="Recorded sessions to point at"
        >
          <span className="text-muted-foreground">Recorded:</span>
          {suggestions.map((session) => (
            <Button key={session.id} size="xs" variant="secondary" onClick={() => complete(session.id)}>
              @{session.id}, {session.steps} steps
            </Button>
          ))}
        </div>
      )}
      <div className="flex items-end gap-2">
        <VoiceButton
          onText={(spoken) =>
            setText((current) => (current.trim() ? `${current.trimEnd()} ${spoken}` : spoken))
          }
        >
          <Textarea
            ref={field}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Ask, describe a change, or report a bug … (@S2#3-5 points at recorded steps)"
            aria-label="Your message"
            rows={2}
            className="max-h-48 min-h-11 resize-none rounded-2xl border-0 bg-background shadow-none focus-visible:ring-1"
          />
        </VoiceButton>
        <Button size="icon" aria-label="Send" onClick={submit} disabled={!text.trim() || send.isPending}>
          <ArrowUp />
        </Button>
      </div>
    </div>
  )
}
