import { useQuery } from '@tanstack/react-query'
import { ChevronLeft, ChevronRight, Pencil, Play, Plus, Trash2 } from 'lucide-react'
import { useState, type DragEvent, type FormEvent } from 'react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { api, projectPath } from '@/lib/api'
import { keys, useAction, useJob } from '@/lib/queries'
import {
  canMove,
  COLUMNS,
  MANUAL,
  PRIORITIES,
  type Board,
  type Column,
  type Kind,
  type Priority,
  type Ticket,
} from '@/lib/tickets'
import { cn } from '@/lib/utils'

const KIND_STYLE: Record<Kind, string> = {
  bug_report: 'bg-destructive/12 text-destructive',
  change_request: 'bg-brand/15',
  new_requirement: 'bg-success/15 text-success',
}
const DRAG_TYPE = 'application/x-atelier-ticket'

/**
 * Step 63 (P7): change requests, bug reports, and new requirements on a Kanban board. A ticket
 * waits in Backlog or To do; Start hands it to the Consistency Keeper, and from then on its
 * column follows that change. No assignees: the board is shared.
 */
export function TicketBoard({ name }: { name: string }) {
  const board = useQuery({
    queryKey: keys.part(name, 'tickets'),
    queryFn: () => api.get<Board>(projectPath(name, '/tickets')),
  })
  if (!board.data) return null
  return <TicketColumns name={name} board={board.data} />
}

export function TicketColumns({ name, board }: { name: string; board: Board }) {
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const [over, setOver] = useState<Column | null>(null)
  const [dragged, setDragged] = useState<Ticket | null>(null)

  const move = (ticket: Ticket, to: Column) => {
    if (canMove(ticket, to))
      action.mutate({ method: 'put', path: `/tickets/${ticket.id}`, body: { column: to } })
  }
  const drop = (event: DragEvent, to: Column) => {
    event.preventDefault()
    setOver(null)
    const id = event.dataTransfer.getData(DRAG_TYPE)
    const ticket = board.tickets.find((t) => t.id === id)
    if (ticket) move(ticket, to)
  }

  return (
    <section aria-label="Tickets" className="space-y-4 rounded-2xl bg-card p-5">
      <header className="flex flex-wrap items-center gap-3">
        <div className="mr-auto">
          <h2 className="text-lg">Tickets</h2>
          <p className="text-sm text-muted-foreground">
            Change requests, bug reports, and new requirements. Drag a ticket to another column, or use its
            arrows; Start hands one to the Consistency Keeper.
          </p>
        </div>
        {!adding && (
          <Button size="sm" onClick={() => setAdding(true)}>
            <Plus /> New ticket
          </Button>
        )}
      </header>
      {board.why_not_start && <p className="text-xs text-muted-foreground">{board.why_not_start}</p>}
      {board.problem && <p className="text-sm text-destructive">{board.problem}</p>}
      {adding && (
        <TicketForm
          kinds={board.kinds}
          submitLabel="Add ticket"
          onCancel={() => setAdding(false)}
          onSubmit={(fields) => {
            action.mutate({ path: '/tickets', body: fields })
            setAdding(false)
          }}
        />
      )}
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
        {COLUMNS.map(({ column, title, help }) => {
          const tickets = board.tickets.filter((t) => t.column === column)
          const droppable = dragged !== null && canMove(dragged, column)
          return (
            <section
              key={column}
              aria-label={title}
              onDragOver={(event) => {
                if (!droppable) return
                event.preventDefault()
                event.dataTransfer.dropEffect = 'move'
                setOver(column)
              }}
              onDragLeave={() => setOver((c) => (c === column ? null : c))}
              onDrop={(event) => drop(event, column)}
              className={cn(
                'flex min-h-32 flex-col gap-2 rounded-xl bg-background p-3 transition-shadow',
                droppable && 'ring-1 ring-border',
                over === column && 'ring-2 ring-brand',
              )}
            >
              <header>
                <h3 className="flex items-baseline gap-2 text-sm font-medium">
                  {title} <span className="text-xs font-normal text-muted-foreground">{tickets.length}</span>
                </h3>
                <p className="text-xs text-muted-foreground">{help}</p>
              </header>
              {tickets.map((ticket) =>
                editing === ticket.id ? (
                  <TicketForm
                    key={ticket.id}
                    kinds={board.kinds}
                    ticket={ticket}
                    submitLabel="Save"
                    onCancel={() => setEditing(null)}
                    onSubmit={(fields) => {
                      action.mutate({ method: 'put', path: `/tickets/${ticket.id}`, body: fields })
                      setEditing(null)
                    }}
                  />
                ) : (
                  <TicketCard
                    key={ticket.id}
                    ticket={ticket}
                    kinds={board.kinds}
                    canStart={!board.why_not_start && !running}
                    onMove={(to) => move(ticket, to)}
                    onStart={() => action.mutate({ path: `/tickets/${ticket.id}/start` })}
                    onEdit={() => setEditing(ticket.id)}
                    onDelete={() => {
                      if (window.confirm(`Remove ticket ${ticket.id}, “${ticket.title}”?`))
                        action.mutate({ method: 'delete', path: `/tickets/${ticket.id}` })
                    }}
                    onDragStart={(event) => {
                      event.dataTransfer.setData(DRAG_TYPE, ticket.id)
                      event.dataTransfer.effectAllowed = 'move'
                      setDragged(ticket)
                    }}
                    onDragEnd={() => {
                      setDragged(null)
                      setOver(null)
                    }}
                  />
                ),
              )}
            </section>
          )
        })}
      </div>
    </section>
  )
}

function TicketCard({
  ticket,
  kinds,
  canStart,
  onMove,
  onStart,
  onEdit,
  onDelete,
  onDragStart,
  onDragEnd,
}: {
  ticket: Ticket
  kinds: Record<Kind, string>
  canStart: boolean
  onMove: (to: Column) => void
  onStart: () => void
  onEdit: () => void
  onDelete: () => void
  onDragStart: (event: DragEvent) => void
  onDragEnd: () => void
}) {
  const following = ticket.column === 'in_progress'
  const index = COLUMNS.findIndex((c) => c.column === ticket.column)
  // The arrows skip In progress: a ticket gets there only through Start.
  const left = [...MANUAL].reverse().find((c) => COLUMNS.findIndex((x) => x.column === c) < index)
  const right = MANUAL.find((c) => COLUMNS.findIndex((x) => x.column === c) > index)
  const label = (column: Column) => COLUMNS.find((c) => c.column === column)?.title
  return (
    <article
      aria-label={`${ticket.id}: ${ticket.title}`}
      draggable={!following}
      onDragStart={onDragStart}
      onDragEnd={onDragEnd}
      className={cn(
        'space-y-2 rounded-lg border bg-card p-3 text-sm shadow-xs',
        !following && 'cursor-grab active:cursor-grabbing',
      )}
    >
      <div className="flex flex-wrap items-center gap-1.5 text-xs">
        <span className="font-mono text-muted-foreground">{ticket.id}</span>
        <span className={cn('rounded-full px-2 py-0.5', KIND_STYLE[ticket.kind])}>{kinds[ticket.kind]}</span>
        <span
          className={cn(
            'rounded-full border px-2 py-0.5',
            ticket.priority === 'high' && 'border-destructive/40 text-destructive',
            ticket.priority === 'low' && 'text-muted-foreground',
          )}
        >
          {ticket.priority}
        </span>
      </div>
      <p className="font-medium">{ticket.title}</p>
      {ticket.description && (
        <p className="line-clamp-3 whitespace-pre-line text-xs text-muted-foreground">{ticket.description}</p>
      )}
      {following && (
        <p className="text-xs">
          {ticket.change ? `Change ${ticket.change}: ` : 'Change: '}
          {ticket.change_status === 'planning' ? 'being planned …' : ticket.change_status}
        </p>
      )}
      {ticket.note && !following && (
        <p className={cn('text-xs', ticket.column === 'done' ? 'text-success' : 'text-warning')}>
          {ticket.note}
        </p>
      )}
      {!following && (
        <div className="flex flex-wrap items-center gap-1">
          {(ticket.column === 'backlog' || ticket.column === 'todo') && (
            <Button
              size="xs"
              disabled={!canStart}
              onClick={onStart}
              title="The Consistency Keeper plans the change"
            >
              <Play /> Start
            </Button>
          )}
          <span className="ml-auto" />
          {left && (
            <Button
              size="icon-xs"
              variant="ghost"
              aria-label={`Move ${ticket.id} to ${label(left)}`}
              onClick={() => onMove(left)}
            >
              <ChevronLeft />
            </Button>
          )}
          {right && (
            <Button
              size="icon-xs"
              variant="ghost"
              aria-label={`Move ${ticket.id} to ${label(right)}`}
              onClick={() => onMove(right)}
            >
              <ChevronRight />
            </Button>
          )}
          <Button size="icon-xs" variant="ghost" aria-label={`Edit ${ticket.id}`} onClick={onEdit}>
            <Pencil />
          </Button>
          <Button size="icon-xs" variant="ghost" aria-label={`Remove ${ticket.id}`} onClick={onDelete}>
            <Trash2 />
          </Button>
        </div>
      )}
    </article>
  )
}

interface Fields {
  title: string
  description: string
  kind: Kind
  priority: Priority
}

export function TicketForm({
  kinds,
  ticket,
  submitLabel,
  onSubmit,
  onCancel,
}: {
  kinds: Record<Kind, string>
  ticket?: Ticket
  submitLabel: string
  onSubmit: (fields: Fields) => void
  onCancel: () => void
}) {
  const [fields, setFields] = useState<Fields>({
    title: ticket?.title ?? '',
    description: ticket?.description ?? '',
    kind: ticket?.kind ?? 'change_request',
    priority: ticket?.priority ?? 'medium',
  })
  const set = <K extends keyof Fields>(key: K, value: Fields[K]) => setFields((f) => ({ ...f, [key]: value }))
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (fields.title.trim()) onSubmit({ ...fields, title: fields.title.trim() })
  }
  const select = 'h-8 rounded-full border bg-background px-3 text-sm'
  return (
    <form
      aria-label={ticket ? `Edit ${ticket.id}` : 'New ticket'}
      onSubmit={submit}
      className="space-y-2 rounded-lg border bg-card p-3"
    >
      <Input
        aria-label="Title"
        placeholder="Title, e.g. “Late fees are wrong after 14 days”"
        value={fields.title}
        maxLength={120}
        onChange={(e) => set('title', e.target.value)}
        autoFocus
      />
      <Textarea
        aria-label="Description"
        placeholder="What should change, or what goes wrong (steps, expected, actual)"
        value={fields.description}
        maxLength={4000}
        rows={3}
        onChange={(e) => set('description', e.target.value)}
        className="text-sm"
      />
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="Kind"
          value={fields.kind}
          onChange={(e) => set('kind', e.target.value as Kind)}
          className={select}
        >
          {(Object.keys(kinds) as Kind[]).map((kind) => (
            <option key={kind} value={kind}>
              {kinds[kind]}
            </option>
          ))}
        </select>
        <select
          aria-label="Priority"
          value={fields.priority}
          onChange={(e) => set('priority', e.target.value as Priority)}
          className={select}
        >
          {PRIORITIES.map((priority) => (
            <option key={priority} value={priority}>
              {priority} priority
            </option>
          ))}
        </select>
        <span className="ml-auto" />
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" size="sm" disabled={!fields.title.trim()}>
          {submitLabel}
        </Button>
      </div>
    </form>
  )
}
