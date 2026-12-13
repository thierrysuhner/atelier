import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { Findings, type Finding } from './Findings'

const mutate = vi.fn()
vi.mock('@/lib/queries', () => ({
  useAction: () => ({ mutate }),
  useJob: () => ({ data: null }),
}))

const finding: Finding = {
  id: 'F-001',
  severity: 'low',
  type: 'naming',
  elements: ['class:Game'],
  explanation: 'Game does two things.',
  suggested_fix: 'Split it.',
}

describe('Findings (step 51, KS6)', () => {
  it('asks for the reason before it ignores a finding', () => {
    render(<Findings name="p" findings={[finding]} canFix fixReason="" />)
    expect(screen.queryByLabelText('Reason for ignoring F-001')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Ignore …' }))
    expect(mutate).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Reason for ignoring F-001'), {
      target: { value: 'One class is enough for a game this small' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Ignore it' }))
    expect(mutate).toHaveBeenCalledWith({
      path: '/design/findings/ignore',
      body: { finding_id: 'F-001', reason: 'One class is enough for a game this small', proposal_id: null },
    })
  })

  it('sends Fix and Ignore of the Requirements Reviewer to its own routes (step 62)', () => {
    mutate.mockClear()
    const requirement = { ...finding, id: 'R-1', type: 'untestable_criterion', elements: ['REQ-004-AC2'] }
    render(<Findings name="p" findings={[requirement]} canFix fixReason="" path="/requirements/findings" />)
    fireEvent.click(screen.getByRole('button', { name: 'Fix' }))
    expect(mutate).toHaveBeenCalledWith({
      path: '/requirements/findings/fix',
      body: { finding_ids: ['R-1'], proposal_id: null },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Ignore …' }))
    fireEvent.click(screen.getByRole('button', { name: 'Ignore it' }))
    expect(mutate).toHaveBeenLastCalledWith({
      path: '/requirements/findings/ignore',
      body: { finding_id: 'R-1', reason: '', proposal_id: null },
    })
  })

  it('can be cancelled', () => {
    mutate.mockClear()
    render(<Findings name="p" findings={[finding]} canFix fixReason="" />)
    fireEvent.click(screen.getByRole('button', { name: 'Ignore …' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByLabelText('Reason for ignoring F-001')).toBeNull()
    expect(mutate).not.toHaveBeenCalled()
  })
})
