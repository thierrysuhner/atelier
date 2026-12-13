import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { collectAnswers, OWN, QuestionForm, SKIP } from './QuestionForm'

const questions = [
  { id: 'Q-001', question: 'Web or command line?', suggested_answers: ['Web', 'CLI'], round: 1 },
  { id: 'Q-002', question: 'Who uses it?', suggested_answers: [], round: 1 },
  { id: 'Q-003', question: 'Which database?', suggested_answers: ['SQLite'], round: 1 },
]

describe('collectAnswers', () => {
  it('counts an untouched question as skipped, never as the first suggestion (R2)', () => {
    expect(collectAnswers(questions, {}, {})).toEqual({ 'Q-001': null, 'Q-002': null, 'Q-003': null })
  })
  it('lets typed text win over a choice, and keeps a chosen suggestion', () => {
    const answers = collectAnswers(
      questions,
      { 'Q-001': 'Web', 'Q-003': SKIP },
      { 'Q-001': ' Both ', 'Q-002': 'Me' },
    )
    expect(answers).toEqual({ 'Q-001': 'Both', 'Q-002': 'Me', 'Q-003': null })
  })
  it('treats "my own answer" without text as skipped', () => {
    expect(collectAnswers(questions, { 'Q-002': OWN }, {})['Q-002']).toBeNull()
  })
})

describe('a question with several answers (step 51, KS7)', () => {
  const devices = [
    {
      id: 'Q-004',
      question: 'Which devices?',
      suggested_answers: ['Desktop', 'Phones', 'Tablets'],
      several: true,
      round: 1,
    },
  ]
  it('sends the ticked answers and the typed text together, or skips when untouched', () => {
    expect(collectAnswers(devices, {}, {}, {})).toEqual({ 'Q-004': null })
    expect(
      collectAnswers(devices, {}, { 'Q-004': ' Smart TVs ' }, { 'Q-004': ['Desktop', 'Phones'] }),
    ).toEqual({
      'Q-004': 'Desktop; Phones; Smart TVs',
    })
  })
  it('shows checkboxes and one free-text field, no "own answer" option', () => {
    const onSubmit = vi.fn()
    render(
      <QuestionForm
        questions={[...questions.slice(0, 1), ...devices]}
        disabled={false}
        onSubmit={onSubmit}
      />,
    )
    expect(screen.getAllByRole('checkbox')).toHaveLength(3)
    expect(screen.queryByText(/my own answer/i)).toBeNull()
    fireEvent.click(screen.getByLabelText('Phones'))
    fireEvent.click(screen.getByLabelText('Tablets'))
    fireEvent.click(screen.getByLabelText('Phones'))
    fireEvent.click(screen.getByRole('button', { name: 'Send answers' }))
    expect(onSubmit).toHaveBeenCalledWith({ 'Q-001': null, 'Q-004': 'Tablets' })
  })
})

describe('QuestionForm', () => {
  it('preselects nothing and sends what was chosen and typed', () => {
    const onSubmit = vi.fn()
    render(<QuestionForm questions={questions} disabled={false} onSubmit={onSubmit} />)
    for (const radio of screen.getAllByRole('radio')) expect(radio).not.toBeChecked()
    fireEvent.click(screen.getByLabelText('Web'))
    fireEvent.change(screen.getByLabelText('Your own answer to question 2'), { target: { value: 'Just me' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send answers' }))
    expect(onSubmit).toHaveBeenCalledWith({ 'Q-001': 'Web', 'Q-002': 'Just me', 'Q-003': null })
  })
  it('cannot send into a busy job', () => {
    render(<QuestionForm questions={questions} disabled onSubmit={vi.fn()} />)
    expect(screen.getByRole('button', { name: 'Send answers' })).toBeDisabled()
  })
})
