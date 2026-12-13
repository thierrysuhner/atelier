import { ChevronDown, FolderGit2, Plus, Sprout } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'

import { ApprovalsPanel } from '@/components/approvals/ApprovalsPanel'
import { AtelierMark } from '@/components/AtelierMark'
import { AgentOrb } from '@/components/AgentOrb'
import { ActivityBeside } from '@/components/chat/Activity'
import { ChatPanel } from '@/components/chat/ChatPanel'
import { CleanUp } from '@/components/CleanUp'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { OutputPanel } from '@/components/output/OutputPanel'
import { PhaseBar } from '@/components/PhaseBar'
import { ResizeHandle } from '@/components/ResizeHandle'
import { ThemeSwitch } from '@/components/ThemeSwitch'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { PHASE_VIEWS, TRACE_VIEW, type View } from '@/lib/phases'
import { toggleOrbStateFor } from '@/lib/orb-state'
import { cn } from '@/lib/utils'
import { usePersistentState } from '@/lib/persistent'
import { useJob, useProject, useProjectEvents, useProjects } from '@/lib/queries'

/**
 * One project: the seven phases on top, the chat on the left, and on the right what waits
 * for the developer (Approvals) above the phase's artefact (Output). The view's title stands
 * in the top bar, beside the project, so the phases and the work start higher up.
 */
const CHAT_DEFAULT = 380
const CHAT_MIN = 300
const CHAT_MAX = 760

export function Workspace({ name, view }: { name: string; view: View }) {
  const project = useProject(name)
  const job = useJob(name)
  const title = [...PHASE_VIEWS, TRACE_VIEW].find((v) => v.view === view)?.title
  const [chatWidth, setChatWidth] = usePersistentState('se-env-chat-width', CHAT_DEFAULT)
  // Step 40: the activity feed as a panel of its own on the right. Shown whenever it is
  // switched on: only while a job ran, the button seemed to do nothing (ski-app, 2026-12-11).
  const [beside, setBeside] = usePersistentState('se-env-activity-beside', false)
  // The chat can be hidden, so the code (or any view) gets the whole width.
  const [chatHidden, setChatHidden] = usePersistentState('se-env-chat-hidden', false)
  const [cleaning, setCleaning] = useState(false)
  useProjectEvents(name)

  if (project.error) {
    return (
      <div className="mx-auto max-w-xl p-10">
        <p className="text-destructive">{project.error.message}</p>
        <Button asChild className="mt-4">
          <Link to="/">All projects</Link>
        </Button>
      </div>
    )
  }
  return (
    <div className="flex h-full flex-col">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-3 px-6 pb-5 pt-4 min-[1400px]:flex-nowrap">
        <Link to="/" className="shrink-0" title="Atelier: all projects">
          <AtelierMark className="size-7" />
          <span className="sr-only">Atelier: all projects</span>
        </Link>
        <ProjectSwitcher name={name} onCleanUp={() => setCleaning(true)} />
        {/* The title stands beside the project from md on, the phases beside the title from 1400px on;
            narrower, each gets a line of its own in the bar. */}
        {title && (
          <h1 className="title-bar order-4 basis-full md:order-none md:shrink-0 md:basis-auto">{title}</h1>
        )}
        {project.data && (
          <PhaseBar
            name={name}
            view={view}
            project={project.data}
            className="order-5 basis-full min-[1400px]:order-none min-[1400px]:min-w-0 min-[1400px]:flex-1 min-[1400px]:basis-0"
          />
        )}
        {project.data && <CostChip cost={project.data.cost} />}
        <div className="ml-auto flex shrink-0 items-center gap-1">
          <Button
            variant="ghost"
            size="icon"
            aria-label={chatHidden ? 'Show the chat' : 'Hide the chat'}
            title={chatHidden ? 'Show the chat' : 'Hide the chat, to see the view in full width'}
            aria-pressed={chatHidden}
            onClick={() => setChatHidden(!chatHidden)}
          >
            {/* The chat's own orb, in place of a sidebar icon (2026-12-13): paler while the
                chat is closed, and moving either way. */}
            <span className={cn('transition-opacity', chatHidden && 'opacity-55 hover:opacity-100')}>
              <AgentOrb state={toggleOrbStateFor(job.data)} size={32} />
            </span>
          </Button>
          <ThemeSwitch />
        </div>
      </header>
      <main
        className={cn(
          'grid min-h-0 flex-1 grid-cols-1 gap-y-6 px-6 pb-6',
          chatHidden
            ? beside && 'lg:grid-cols-[minmax(0,1fr)_340px] lg:gap-x-6'
            : beside
              ? 'lg:grid-cols-[var(--chat-width)_20px_minmax(0,1fr)_340px] lg:gap-x-6'
              : 'lg:grid-cols-[var(--chat-width)_20px_minmax(0,1fr)]',
        )}
        style={{ '--chat-width': `${chatWidth}px` } as React.CSSProperties}
      >
        {!chatHidden && (
          <>
            <ErrorBoundary label="The chat">
              <ChatPanel name={name} view={view} beside={beside} onBeside={setBeside} />
            </ErrorBoundary>
            <ResizeHandle
              width={chatWidth}
              onWidth={setChatWidth}
              min={CHAT_MIN}
              max={CHAT_MAX}
              initial={CHAT_DEFAULT}
              label="Width of the chat"
            />
          </>
        )}
        {/* The column scrolls; its parts keep their full height (*:shrink-0). Without it, a
            part with overflow: hidden (the border beam around the questions) was squeezed to
            the column's height and the questions below were cut off, with nothing to scroll. */}
        <div className="flex min-h-0 flex-col gap-6 overflow-y-auto pr-1 *:shrink-0">
          {cleaning && (
            <ErrorBoundary label="Clean up">
              <CleanUp name={name} onClose={() => setCleaning(false)} />
            </ErrorBoundary>
          )}
          <ErrorBoundary label="Waiting for you">
            <ApprovalsPanel name={name} view={view} />
          </ErrorBoundary>
          <ErrorBoundary key={view} label="This view">
            <OutputPanel name={name} view={view} />
          </ErrorBoundary>
        </div>
        {beside && (
          <ErrorBoundary label="The activity">
            <ActivityBeside name={name} onClose={() => setBeside(false)} />
          </ErrorBoundary>
        )}
      </main>
    </div>
  )
}

function ProjectSwitcher({ name, onCleanUp }: { name: string; onCleanUp: () => void }) {
  const projects = useProjects()
  const navigate = useNavigate()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" className="-ml-2 gap-2 px-3">
          <FolderGit2 className="text-muted-foreground" />
          {name}
          <ChevronDown className="text-muted-foreground" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        {projects.data?.map((other) => (
          <DropdownMenuItem key={other} onSelect={() => navigate(`/projects/${other}`)}>
            {other}
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={onCleanUp}>
          <Sprout className="size-4" /> Clean up …
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => navigate('/')}>
          <Plus className="size-4" /> New project
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function formatUsd(amount: number): string {
  if (!amount) return '$0.00'
  if (amount < 0.0001) return '< $0.0001'
  return amount < 1 ? `$${amount.toFixed(4)}` : `$${amount.toFixed(2)}`
}

function CostChip({ cost }: { cost: { spent_usd: number; message: string } }) {
  // No cap of our own since 2026-12-11: what the project has spent, nothing more.
  return (
    <span className="chip-glass shrink-0" title={cost.message}>
      {formatUsd(cost.spent_usd)}
    </span>
  )
}
