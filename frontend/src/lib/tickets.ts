/** Step 63: the ticket board's data, and where a ticket may be moved by hand. */

export type Column = 'backlog' | 'todo' | 'in_progress' | 'done'
export type Kind = 'change_request' | 'bug_report' | 'new_requirement'
export type Priority = 'high' | 'medium' | 'low'

export interface Ticket {
  id: string
  title: string
  description: string
  kind: Kind
  priority: Priority
  column: Column
  /** The change it started (C-00n), while the ticket follows it. */
  change: string | null
  change_status: string | null
  note: string
  created: string
  updated: string
}

export interface Board {
  tickets: Ticket[]
  kinds: Record<Kind, string>
  /** Why no ticket can be started now (a change runs, or it's before the code phase). */
  why_not_start: string | null
  /** Why the board is empty though there is a tickets file (it can't be read; review of PR #26). */
  problem?: string | null
}

export const COLUMNS: { column: Column; title: string; help: string }[] = [
  { column: 'backlog', title: 'Backlog', help: 'Collected, not decided yet.' },
  { column: 'todo', title: 'To do', help: 'Next: Start hands one to the Consistency Keeper.' },
  { column: 'in_progress', title: 'In progress', help: 'Follows its change in the plan above.' },
  { column: 'done', title: 'Done', help: 'Changed, or closed without a change.' },
]
export const MANUAL: Column[] = ['backlog', 'todo', 'done']
export const PRIORITIES: Priority[] = ['high', 'medium', 'low']
/** Where a ticket may go by hand: In progress only through Start, nothing while it is there. */
export function canMove(ticket: Ticket, to: Column): boolean {
  return ticket.column !== 'in_progress' && ticket.column !== to && MANUAL.includes(to)
}
