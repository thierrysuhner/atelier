import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { CHANGE_COLORS, kindOf } from '@/lib/change-colors'

import { ChangeLegend, ChangeList } from './ChangeColors'

describe('the colors of a change (step 60)', () => {
  it('reads what a line of the design diff did', () => {
    expect(kindOf('class Loan added: in library')).toBe('added')
    expect(kindOf('relation OrderService → UnitOfWork removed: association')).toBe('removed')
    expect(kindOf('method LoanService.borrow changed: borrow() → borrow(id: int)')).toBe('changed')
    expect(kindOf('class Loan renamed: → Lending')).toBe('changed')
    expect(kindOf('component mail removed')).toBe('removed')
    // The detail after the colon doesn't count, only what the element went through.
    expect(kindOf('message SC-01 added: Member → Shelf.removed_books')).toBe('added')
    expect(kindOf('nothing in the model')).toBeNull()
  })

  it('gives each line the color its element has in the diagrams', () => {
    render(<ChangeList changes={['class Fine added: in library', 'component mail removed', 'a note']} />)
    const swatch = (text: string) => screen.getByText(text).previousElementSibling as HTMLElement
    expect(swatch('class Fine added: in library').style.backgroundColor).toBe('rgb(201, 235, 201)')
    expect(swatch('component mail removed').style.backgroundColor).toBe('rgb(246, 198, 198)')
    expect(swatch('a note').style.backgroundColor).toBe('')
  })

  it('has a legend with the same three colors', () => {
    const { container } = render(<ChangeLegend />)
    expect(screen.getByText(/added \(after\)/)).toBeInTheDocument()
    expect(screen.getByText(/removed \(before\)/)).toBeInTheDocument()
    expect(container.querySelectorAll('[aria-hidden]')).toHaveLength(Object.keys(CHANGE_COLORS).length)
  })
})
