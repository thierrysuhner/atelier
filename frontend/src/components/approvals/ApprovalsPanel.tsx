import { BorderBeam } from 'border-beam'
import { ArrowRight, ChevronDown } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'

import { type ApprovalItem, beamTarget, useApprovalItems } from '@/components/approvals/items'
import { Button } from '@/components/ui/button'
import type { View } from '@/lib/phases'
import { useJob } from '@/lib/queries'
import { usePersistentState } from '@/lib/persistent'
import { useTheme } from '@/lib/theme-context'
import { cn } from '@/lib/utils'

/**
 * Everything that waits for the developer, most urgent first: questions, proposals, the
 * current phase's approval and the next phase, the change plan's next action, drift. The
 * first one gets the border beam: the card to act on next (none while a job runs).
 */
export function ApprovalsPanel({ name, view }: { name: string; view: View }) {
  const items = useApprovalItems(name)
  const job = useJob(name)
  const { theme } = useTheme()
  const running = job.data?.status === 'running'
  const [open, setOpen] = usePersistentState('se-env-approvals-open', true)
  const next = beamTarget(items, running, view)
  return (
    <section aria-labelledby="approvals-title" className="space-y-3">
      <h2 id="approvals-title" className="text-sm text-muted-foreground">
        <button
          type="button"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          aria-controls="approvals-list"
          className="flex items-center gap-2 rounded-full pr-2 transition hover:text-foreground"
        >
          <ChevronDown className={cn('size-4 transition-transform', !open && '-rotate-90')} />
          Waiting for you
          <span className="chip-glass tabular-nums">{items.length}</span>
          {!open && items.length > 0 && <span className="max-w-96 truncate text-xs">{items[0].title}</span>}
        </button>
      </h2>
      {open && (
        <div id="approvals-list">
          {items.length === 0 && (
            <p className="rounded-2xl bg-card px-5 py-4 text-sm text-muted-foreground">
              {running ? 'An agent is working; its results appear here.' : 'Nothing waits for you right now.'}
            </p>
          )}
          <ul className="grid gap-3 xl:grid-cols-2">
            {items.map((item, index) => (
              <li key={item.key} data-next={index === next ? 'true' : undefined}>
                <NextBeam active={index === next} theme={theme}>
                  <ApprovalCard item={item} name={name} current={item.view === view} />
                </NextBeam>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

/** The border beam around the card to act on next. */
export function NextBeam({
  active,
  theme,
  children,
}: {
  active: boolean
  theme: 'light' | 'dark'
  children: ReactNode
}) {
  if (!active) return <>{children}</>
  return (
    <BorderBeam
      size="md"
      colorVariant="sunset"
      theme={theme}
      saturation={0.7}
      strength={0.85}
      borderRadius={18}
    >
      {children}
    </BorderBeam>
  )
}

function ApprovalCard({ item, name, current }: { item: ApprovalItem; name: string; current: boolean }) {
  return (
    <div className="flex h-full min-w-0 flex-col gap-3 rounded-[18px] bg-card p-5 [overflow-wrap:anywhere]">
      <div>
        <div className="font-medium">{item.title}</div>
        {item.detail && <p className="mt-1 text-sm text-muted-foreground">{item.detail}</p>}
        {item.log && item.log.length > 0 && (
          <details className="mt-2 text-sm">
            <summary className="cursor-pointer text-xs">What was tried ({item.log.length})</summary>
            <ol aria-label="What was tried" className="mt-1 list-decimal space-y-1 pl-5 text-xs">
              {item.log.map((line, index) => (
                <li key={index}>{line}</li>
              ))}
            </ol>
          </details>
        )}
      </div>
      <div className="mt-auto flex flex-wrap items-center gap-2">
        {item.actions}
        {item.view && item.anchor && (
          <Button asChild variant="ghost" size="sm">
            <Link to={`/projects/${name}/${item.view}#${item.anchor.id}`}>
              {item.anchor.label} <ArrowRight />
            </Link>
          </Button>
        )}
        {item.view && !current && !item.anchor && (
          <Button asChild variant="ghost" size="sm">
            <Link to={`/projects/${name}/${item.view}`}>
              Open <ArrowRight />
            </Link>
          </Button>
        )}
      </div>
    </div>
  )
}
