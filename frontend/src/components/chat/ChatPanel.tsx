import { RotateCcw, X } from 'lucide-react'
import { useEffect, useRef } from 'react'
import ReactMarkdown from 'react-markdown'
import { useSearchParams } from 'react-router'
import remarkGfm from 'remark-gfm'

import { AgentOrb } from '@/components/AgentOrb'
import { orbStateFor } from '@/lib/orb-state'
import { Activity } from '@/components/chat/Activity'
import { ChatInput } from '@/components/chat/ChatInput'
import { Button } from '@/components/ui/button'
import type { View } from '@/lib/phases'
import { useAction, useChat, useJob } from '@/lib/queries'
import type { ChatMessage, Job } from '@/lib/types'
import { cn } from '@/lib/utils'

/** The chat with the agents (R3, R7): every message says which agent answered. */
export function ChatPanel({
  name,
  view,
  beside = false,
  onBeside = () => {},
}: {
  name: string
  view: View
  beside?: boolean
  onBeside?: (value: boolean) => void
}) {
  const chat = useChat(name)
  const job = useJob(name)
  const [params, setParams] = useSearchParams()
  const element = params.get('element')
  const bottom = useRef<HTMLDivElement>(null)

  const count = chat.data?.length ?? 0
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' })
  }, [count, job.data?.progress])

  return (
    <section aria-label="Chat" className="flex min-h-0 min-w-0 flex-col rounded-2xl bg-card">
      <div className="min-h-0 flex-1 space-y-4 overflow-x-hidden overflow-y-auto p-5">
        {chat.data?.length === 0 && (
          <p className="text-sm text-muted-foreground">Ask a question or describe what you need.</p>
        )}
        {chat.data?.map((message, index) => (
          <Message key={index} message={message} />
        ))}
        <JobStatus name={name} job={job.data ?? null} />
        <div ref={bottom} />
      </div>
      <Activity name={name} beside={beside} onBeside={onBeside} />
      <div className="border-t p-3">
        {element && (
          <div className="mb-2 flex items-center gap-2">
            <span className="chip-glass">
              about <code className="font-mono">{element}</code>
            </span>
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="Not about this element"
              onClick={() => {
                params.delete('element')
                setParams(params, { replace: true })
              }}
            >
              <X />
            </Button>
          </div>
        )}
        <ChatInput name={name} view={view} element={element} />
      </div>
    </section>
  )
}

function Message({ message }: { message: ChatMessage }) {
  if (message.role === 'system') {
    return <p className="text-xs break-words text-muted-foreground">{message.text}</p>
  }
  const mine = message.role === 'developer'
  return (
    <div className={cn('flex min-w-0 flex-col gap-1', mine && 'items-end')}>
      {!mine && message.agent && <span className="text-xs font-medium text-brand">{message.agent}</span>}
      {message.context.element && (
        <span className="chip-glass">
          about <code className="font-mono">{message.context.element}</code>
        </span>
      )}
      <div
        className={cn(
          'prose-chat min-w-0 max-w-[92%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed',
          mine ? 'bg-primary text-primary-foreground' : 'bg-background',
        )}
      >
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{message.text}</ReactMarkdown>
      </div>
    </div>
  )
}

/** The running job with its orb, or a failed one with Retry (R8). */
function JobStatus({ name, job }: { name: string; job: Job | null }) {
  const action = useAction(name)
  if (!job || job.status === 'done') return null
  if (job.status === 'running') {
    return (
      <div className="flex items-center gap-3 rounded-2xl bg-background px-4 py-3" role="status">
        <AgentOrb state={orbStateFor(job)} size={32} />
        <div className="min-w-0 text-sm">
          <div className="font-medium">{job.label}</div>
          <div className="truncate text-muted-foreground">{job.progress}</div>
        </div>
      </div>
    )
  }
  return (
    <div className="space-y-3 rounded-2xl border border-destructive/30 bg-background px-4 py-3" role="alert">
      <p className="text-sm">
        <span className="font-medium">{job.label} failed.</span> {job.error}
      </p>
      <div className="flex gap-2">
        <Button size="sm" onClick={() => action.mutate({ path: '/job/retry' })}>
          <RotateCcw /> Retry
        </Button>
        <Button size="sm" variant="ghost" onClick={() => action.mutate({ path: '/job/dismiss' })}>
          Dismiss
        </Button>
      </div>
    </div>
  )
}
