import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { canMove, type Board, type Ticket } from '@/lib/tickets'

import { TicketColumns } from './TicketBoard'

const mutate = vi.fn()
let job: { status: string } | null = null
vi.mock('@/lib/queries', () => ({
  keys: { part: (name: string, part: string) => ['project', name, part] },
  useAction: () => ({ mutate }),
  useJob: () => ({ data: job }),
}))

function ticket(id: string, column: Ticket['column'], extra: Partial<Ticket> = {}): Ticket {
  return {
    id,
    title: `Ticket ${id}`,
    description: '',
    kind: 'change_request',
    priority: 'medium',
    column,
    change: null,
    change_status: null,
    note: '',
    created: '2026-12-13T10:00:00+00:00',
    updated: '2026-12-13T10:00:00+00:00',
    ...extra,
  }
}

const kinds = {
  change_request: 'Change request',
  bug_report: 'Bug report',
  new_requirement: 'New requirement',
}

function board(tickets: Ticket[], why_not_start: string | null = null): Board {
  return { tickets, kinds, why_not_start }
}

beforeEach(() => {
  mutate.mockClear()
  job = null
})

describe('TicketBoard (step 63)', () => {
  it('shows every ticket in its column', () => {
    render(
      <TicketColumns
        name="p"
        board={board([
          ticket('T-001', 'backlog'),
          ticket('T-002', 'in_progress', { change: 'C-003', change_status: 'running' }),
          ticket('T-003', 'done', { note: 'Done with change C-001.' }),
        ])}
      />,
    )
    const inProgress = screen.getByRole('region', { name: 'In progress' })
    expect(within(inProgress).getByText('Ticket T-002')).toBeTruthy()
    expect(within(inProgress).getByText('Change C-003: running')).toBeTruthy()
    expect(within(screen.getByRole('region', { name: 'Backlog' })).getByText('Ticket T-001')).toBeTruthy()
    expect(
      within(screen.getByRole('region', { name: 'Done' })).getByText('Done with change C-001.'),
    ).toBeTruthy()
  })

  it('says why it is empty when the tickets file cannot be read', () => {
    render(<TicketColumns name="p" board={{ ...board([]), problem: 'The tickets file can’t be read.' }} />)
    expect(screen.getByText('The tickets file can’t be read.')).toBeTruthy()
  })

  it('shows a ticket being planned before it has a change number', () => {
    render(
      <TicketColumns
        name="p"
        board={board([ticket('T-001', 'in_progress', { change_status: 'planning' })])}
      />,
    )
    expect(screen.getByText('Change: being planned …')).toBeTruthy()
  })

  it('moves a ticket with its arrows, past In progress', () => {
    render(<TicketColumns name="p" board={board([ticket('T-001', 'todo')])} />)
    fireEvent.click(screen.getByRole('button', { name: 'Move T-001 to Done' }))
    expect(mutate).toHaveBeenCalledWith({ method: 'put', path: '/tickets/T-001', body: { column: 'done' } })
    fireEvent.click(screen.getByRole('button', { name: 'Move T-001 to Backlog' }))
    expect(mutate).toHaveBeenLastCalledWith({
      method: 'put',
      path: '/tickets/T-001',
      body: { column: 'backlog' },
    })
  })

  it('moves a ticket by drag and drop', () => {
    render(<TicketColumns name="p" board={board([ticket('T-001', 'backlog')])} />)
    const data = new Map<string, string>()
    const dataTransfer = {
      setData: (type: string, value: string) => data.set(type, value),
      getData: (type: string) => data.get(type) ?? '',
      effectAllowed: '',
      dropEffect: '',
    }
    fireEvent.dragStart(screen.getByRole('article', { name: 'T-001: Ticket T-001' }), { dataTransfer })
    const todo = screen.getByRole('region', { name: 'To do' })
    fireEvent.dragOver(todo, { dataTransfer })
    fireEvent.drop(todo, { dataTransfer })
    expect(mutate).toHaveBeenCalledWith({ method: 'put', path: '/tickets/T-001', body: { column: 'todo' } })
  })

  it('keeps a ticket in progress with its change', () => {
    const following = ticket('T-001', 'in_progress', { change: 'C-001', change_status: 'planned' })
    expect(canMove(following, 'done')).toBe(false)
    expect(canMove(ticket('T-002', 'todo'), 'in_progress')).toBe(false)
    expect(canMove(ticket('T-002', 'todo'), 'todo')).toBe(false)
    expect(canMove(ticket('T-002', 'todo'), 'done')).toBe(true)
    render(<TicketColumns name="p" board={board([following])} />)
    const card = screen.getByRole('article', { name: 'T-001: Ticket T-001' })
    expect(card.getAttribute('draggable')).toBe('false')
    expect(within(card).queryByRole('button')).toBeNull()
  })

  it('starts a ticket only when a change can start', () => {
    const { rerender } = render(<TicketColumns name="p" board={board([ticket('T-001', 'todo')])} />)
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(mutate).toHaveBeenCalledWith({ path: '/tickets/T-001/start' })

    rerender(
      <TicketColumns name="p" board={board([ticket('T-001', 'todo')], 'Change C-001 is in progress.')} />,
    )
    expect(screen.getByText('Change C-001 is in progress.')).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Start' }) as HTMLButtonElement).disabled).toBe(true)

    job = { status: 'running' }
    rerender(<TicketColumns name="p" board={board([ticket('T-001', 'todo')])} />)
    expect((screen.getByRole('button', { name: 'Start' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('adds a ticket with its kind and priority, without an assignee', () => {
    render(<TicketColumns name="p" board={board([])} />)
    fireEvent.click(screen.getByRole('button', { name: 'New ticket' }))
    const form = screen.getByRole('form', { name: 'New ticket' })
    expect(within(form).queryByLabelText(/assign/i)).toBeNull()
    fireEvent.change(within(form).getByLabelText('Title'), { target: { value: '  Late fees are wrong ' } })
    fireEvent.change(within(form).getByLabelText('Description'), { target: { value: 'Day 15 costs 0.' } })
    fireEvent.change(within(form).getByLabelText('Kind'), { target: { value: 'bug_report' } })
    fireEvent.change(within(form).getByLabelText('Priority'), { target: { value: 'high' } })
    fireEvent.click(within(form).getByRole('button', { name: 'Add ticket' }))
    expect(mutate).toHaveBeenCalledWith({
      path: '/tickets',
      body: {
        title: 'Late fees are wrong',
        description: 'Day 15 costs 0.',
        kind: 'bug_report',
        priority: 'high',
      },
    })
    expect(screen.queryByRole('form', { name: 'New ticket' })).toBeNull()
  })

  it('edits a ticket, and asks before removing one', () => {
    render(<TicketColumns name="p" board={board([ticket('T-001', 'backlog')])} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit T-001' }))
    const form = screen.getByRole('form', { name: 'Edit T-001' })
    fireEvent.change(within(form).getByLabelText('Title'), { target: { value: 'Renamed' } })
    fireEvent.click(within(form).getByRole('button', { name: 'Save' }))
    expect(mutate).toHaveBeenCalledWith({
      method: 'put',
      path: '/tickets/T-001',
      body: { title: 'Renamed', description: '', kind: 'change_request', priority: 'medium' },
    })

    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    fireEvent.click(screen.getByRole('button', { name: 'Remove T-001' }))
    expect(mutate).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Remove T-001' }))
    expect(mutate).toHaveBeenLastCalledWith({ method: 'delete', path: '/tickets/T-001' })
    confirm.mockRestore()
  })
})
