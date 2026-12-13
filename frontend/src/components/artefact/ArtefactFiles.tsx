import { FilePlus2, FileText, Maximize, MessageSquare, Minimize, Pencil, Save, Trash2, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useParams, useSearchParams } from 'react-router'

import { CodeEditor } from '@/components/artefact/Editors'
import { ChatPanel } from '@/components/chat/ChatPanel'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useAction, useArtefacts, useFile, useJob } from '@/lib/queries'
import { EXPANDED_CLASSES, useExpanded } from '@/lib/expanded'
import { usePersistentState } from '@/lib/persistent'
import type { View } from '@/lib/phases'
import type { ArtefactName } from '@/lib/types'
import { cn } from '@/lib/utils'

/** The open file's height in its place: taller than the editors' default, and more on a tall
 * window (2026-12-13: the code viewer was too low). */
const VIEWER_HEIGHT = 'max(560px, calc(100dvh - 300px))'

/**
 * An artefact's files: a list, the open file in Monaco (read-only), and Edit / New file
 * (the developer's hand edit, R3). The open file and line live in the URL (`file`, `line`),
 * so a jump from the trace view opens the right place.
 */
export function ArtefactFiles({
  name,
  artefact,
  order = (files) => files,
  label = (path) => path,
  aside,
}: {
  name: string
  artefact: ArtefactName
  order?: (files: string[]) => string[]
  label?: (path: string) => string
  aside?: (path: string) => React.ReactNode
}) {
  const artefacts = useArtefacts(name)
  const overview = artefacts.data?.find((a) => a.artefact === artefact)
  const [params, setParams] = useSearchParams()
  const [creating, setCreating] = useState(false)
  // Full screen: the file over the whole window, for reading long code; Esc goes back, as for
  // the diagrams and the trace graph (the same hook, PR #16). Held here, not in the open file,
  // so choosing another file in the list beside it stays in full screen (2026-12-13).
  const [full, setFull] = useExpanded()
  // In full screen the chat can be opened beside the file, and closed again (remembered).
  const [chatOpen, setChatOpen] = usePersistentState('se-env-full-screen-chat', false)
  const view = useParams().view as View | undefined
  const dialog = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!full) return
    // A modal view: the keyboard stays in it, and the page behind doesn't scroll (review of
    // PR #19: Tab reached the chat behind the backdrop).
    const keep = (event: FocusEvent) => {
      if (dialog.current && !dialog.current.contains(event.target as Node)) dialog.current.focus()
    }
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    document.addEventListener('focusin', keep)
    return () => {
      document.removeEventListener('focusin', keep)
      document.body.style.overflow = overflow
    }
  }, [full])
  if (!overview) return null
  const files = order(overview.files)
  const requested = params.get('file')
  const open = requested && files.includes(requested) ? requested : files[0]
  const line = requested === open ? Number(params.get('line')) || null : null

  function choose(path: string) {
    params.set('file', path)
    params.delete('line')
    setParams(params, { replace: true })
    setCreating(false)
  }

  if (!files.length && !creating) {
    return (
      <div className="flex items-center justify-between gap-4 rounded-2xl bg-card p-6">
        <p className="text-sm text-muted-foreground">Nothing yet. {overview.created_by}</p>
        <Button variant="ghost" size="sm" onClick={() => setCreating(true)}>
          <FilePlus2 /> New file
        </Button>
      </div>
    )
  }
  const showChat = full && chatOpen && view !== undefined
  const chatButton = full && view !== undefined && (
    <Button
      size="sm"
      variant={chatOpen ? 'secondary' : 'ghost'}
      aria-pressed={chatOpen}
      title={chatOpen ? 'Close the chat' : 'Open the chat beside the file'}
      onClick={() => setChatOpen(!chatOpen)}
    >
      <MessageSquare /> Chat
    </Button>
  )
  return (
    <>
      {full && <div aria-hidden className="fixed inset-0 z-40 bg-black/40" onClick={() => setFull(false)} />}
      {/* The same elements in both sizes, so the open file's editor isn't mounted anew: its
          scroll position and an edit in progress are kept (PR #19). */}
      <div
        ref={dialog}
        role={full ? 'dialog' : undefined}
        aria-modal={full ? true : undefined}
        aria-label={full ? open : undefined}
        tabIndex={full ? -1 : undefined}
        className={cn(
          'grid gap-4 rounded-2xl bg-card p-4',
          full
            ? cn(
                EXPANDED_CLASSES,
                'grid-rows-[minmax(0,1fr)] overflow-hidden outline-none',
                showChat
                  ? 'grid-cols-[minmax(280px,360px)_minmax(160px,220px)_minmax(0,1fr)]'
                  : 'grid-cols-[minmax(160px,240px)_minmax(0,1fr)]',
              )
            : 'xl:grid-cols-[minmax(200px,260px)_1fr]',
        )}
      >
        {showChat && (
          <div className="flex min-h-0 [&>section]:flex-1 [&>section]:bg-background">
            <ChatPanel name={name} view={view} />
          </div>
        )}
        <nav aria-label="Files" className={cn('min-w-0 space-y-0.5', full && 'overflow-y-auto')}>
          {files.map((path) => (
            <button
              key={path}
              type="button"
              onClick={() => choose(path)}
              aria-current={path === open && !creating ? 'true' : undefined}
              className={cn(
                'flex w-full items-center gap-2 truncate rounded-lg px-2.5 py-1.5 text-left font-mono text-xs transition',
                path === open && !creating ? 'bg-background' : 'hover:bg-accent',
              )}
              title={path}
            >
              <FileText className="size-3.5 shrink-0 text-muted-foreground" />
              <span className="truncate">{label(path)}</span>
            </button>
          ))}
          {!full && (
            <button
              type="button"
              onClick={() => setCreating(true)}
              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-muted-foreground hover:bg-accent"
            >
              <FilePlus2 className="size-3.5" /> New file …
            </button>
          )}
        </nav>
        <div className={cn('min-w-0', full ? 'flex min-h-0 flex-col' : 'space-y-3')}>
          {creating ? (
            <NewFile name={name} artefact={artefact} example={overview.example_path} onDone={choose} />
          ) : (
            open && (
              <OpenFile
                key={open}
                name={name}
                artefact={artefact}
                path={open}
                line={line}
                editable={overview.editable.includes(open)}
                deletable={overview.deletable.includes(open)}
                aside={aside?.(open)}
                full={full}
                onFull={setFull}
                tools={chatButton}
              />
            )
          )}
        </div>
      </div>
    </>
  )
}

function OpenFile({
  name,
  artefact,
  path,
  line,
  editable,
  deletable,
  aside,
  full,
  onFull,
  tools,
}: {
  name: string
  artefact: ArtefactName
  path: string
  line: number | null
  editable: boolean
  deletable: boolean
  aside?: React.ReactNode
  full: boolean
  onFull: (value: boolean) => void
  tools?: React.ReactNode
}) {
  const file = useFile(name, path)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<string | null>(null)
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  if (!file.data) return null
  const remove = deletable && (
    <DeleteFile name={name} artefact={artefact} path={path} disabled={running || editing} />
  )
  if (file.data.text === null) {
    return (
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-sm text-muted-foreground">{path} isn’t a text file, so it can’t be shown here.</p>
        <div className="ml-auto">{remove}</div>
      </div>
    )
  }
  const text = draft ?? file.data.text
  const changed = draft !== null && draft !== file.data.text

  function save() {
    action.mutate(
      { method: 'put', path: `/artefacts/${artefact}/files`, body: { path, text } },
      { onSuccess: (answer) => answer.notices.every((n) => n.kind !== 'error') && stop() },
    )
  }
  function stop() {
    setEditing(false)
    setDraft(null)
  }

  const size = (
    <Button
      size="sm"
      variant="ghost"
      aria-label={full ? 'Back to its place (Esc)' : 'Full screen'}
      title={full ? 'Back to its place (Esc)' : 'Full screen'}
      onClick={() => onFull(!full)}
    >
      {full ? <Minimize /> : <Maximize />}
    </Button>
  )

  return (
    <>
      <div className={full ? 'flex min-h-0 flex-1 flex-col gap-3' : 'space-y-3'}>
        <div className="flex flex-wrap items-center gap-2">
          <code className="font-mono text-xs text-muted-foreground">{path}</code>
          <div className="ml-auto flex gap-2">
            {editing ? (
              <>
                <Button size="sm" disabled={!changed || running || action.isPending} onClick={save}>
                  <Save /> Save
                </Button>
                <Button size="sm" variant="ghost" onClick={stop}>
                  <X /> Cancel
                </Button>
              </>
            ) : (
              <>
                {remove}
                {editable && (
                  <Button size="sm" variant="secondary" disabled={running} onClick={() => setEditing(true)}>
                    <Pencil /> Edit
                  </Button>
                )}
              </>
            )}
            {tools}
            {size}
          </div>
        </div>
        {!full && aside}
        {/* Always this wrapper, so the editor isn't mounted anew. In full screen it takes the
            room the header leaves, also when the header wraps (review of PR #19: a computed
            height cut off the file's last lines). */}
        <div className={full ? 'min-h-0 flex-1 [&>div]:h-full' : undefined}>
          <CodeEditor
            path={path}
            value={text}
            readOnly={!editing}
            line={editing ? null : line}
            onChange={(next) => setDraft(next)}
            height={full ? '100%' : VIEWER_HEIGHT}
          />
        </div>
        {editing && (
          <p className="text-xs text-muted-foreground">
            Saving counts as your edit (a hand edit). Agents’ changes come as proposals.
          </p>
        )}
      </div>
    </>
  )
}

/** Delete asks once more: the file goes in a commit of its own (a hand edit, R5). */
function DeleteFile({
  name,
  artefact,
  path,
  disabled,
}: {
  name: string
  artefact: ArtefactName
  path: string
  disabled: boolean
}) {
  const [asking, setAsking] = useState(false)
  const action = useAction(name)
  if (!asking) {
    return (
      <Button size="sm" variant="ghost" disabled={disabled} onClick={() => setAsking(true)}>
        <Trash2 /> Delete
      </Button>
    )
  }
  return (
    <span className="flex items-center gap-2 text-xs text-muted-foreground">
      Delete {path}?
      <Button
        size="sm"
        variant="destructive"
        disabled={disabled || action.isPending}
        onClick={() =>
          action.mutate(
            { method: 'delete', path: `/artefacts/${artefact}/files?path=${encodeURIComponent(path)}` },
            { onSettled: () => setAsking(false) },
          )
        }
      >
        <Trash2 /> Delete it
      </Button>
      <Button size="sm" variant="ghost" onClick={() => setAsking(false)}>
        Cancel
      </Button>
    </span>
  )
}

function NewFile({
  name,
  artefact,
  example,
  onDone,
}: {
  name: string
  artefact: ArtefactName
  example: string
  onDone: (path: string) => void
}) {
  const [path, setPath] = useState('')
  const [text, setText] = useState('')
  const action = useAction(name)
  return (
    <div className="space-y-3">
      <Input
        aria-label="Path of the new file"
        placeholder={example}
        value={path}
        onChange={(e) => setPath(e.target.value)}
        className="bg-background font-mono text-xs"
      />
      <CodeEditor path={path || example} value={text} readOnly={false} onChange={setText} height={320} />
      <Button
        size="sm"
        disabled={!path.trim() || action.isPending}
        onClick={() =>
          action.mutate(
            { method: 'put', path: `/artefacts/${artefact}/files`, body: { path: path.trim(), text } },
            { onSuccess: (answer) => answer.notices.every((n) => n.kind !== 'error') && onDone(path.trim()) },
          )
        }
      >
        <Save /> Save the new file
      </Button>
    </div>
  )
}
