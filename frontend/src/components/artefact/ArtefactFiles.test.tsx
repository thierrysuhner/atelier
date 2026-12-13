import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ArtefactFiles } from './ArtefactFiles'

vi.mock('@/lib/queries', () => ({
  useArtefacts: () => ({
    data: [
      {
        artefact: 'code',
        files: ['src/app.py', 'src/models.py'],
        editable: ['src/app.py', 'src/models.py'],
        deletable: [],
        created_by: '',
        example_path: 'src/new.py',
      },
    ],
  }),
  useFile: (_name: string, path: string) => ({ data: { text: `# ${path}\n` } }),
  useAction: () => ({ mutate: vi.fn(), isPending: false }),
  useJob: () => ({ data: null }),
}))

// Monaco doesn't run in jsdom: a stand-in that shows the height it was given, and takes
// edits like the editor.
vi.mock('@/components/artefact/Editors', () => ({
  CodeEditor: ({
    value,
    height,
    onChange,
  }: {
    value: string
    height?: string
    onChange?: (value: string) => void
  }) => (
    <textarea
      data-testid="editor"
      data-height={height ?? ''}
      value={value}
      onChange={(event) => onChange?.(event.target.value)}
    />
  ),
}))

// The chat needs the whole app: a stand-in that says it is there.
vi.mock('@/components/chat/ChatPanel', () => ({
  ChatPanel: ({ view }: { view: string }) => <section aria-label="Chat">the chat of {view}</section>,
}))

function show() {
  render(
    <MemoryRouter initialEntries={['/projects/p/code']}>
      <button>the chat behind</button>
      <Routes>
        <Route
          path="/projects/:name/:view"
          element={<ArtefactFiles name="p" artefact="code" aside={() => <p>the class list</p>} />}
        />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => localStorage.clear())

describe('ArtefactFiles: full screen', () => {
  it('shows the open file over the whole window and shrinks it again', () => {
    show()
    expect(screen.queryByRole('dialog')).toBeNull()
    // Taller than the editors' default in its place (2026-12-13).
    expect(screen.getByTestId('editor').dataset.height).toBe('max(560px, calc(100dvh - 300px))')

    fireEvent.click(screen.getByRole('button', { name: 'Full screen' })) // as the diagrams' (PR #16)
    const dialog = screen.getByRole('dialog', { name: 'src/app.py' })
    expect(dialog).toContainElement(screen.getByTestId('editor'))
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    // It fills what the header leaves, also when the header wraps (review of PR #19).
    expect(screen.getByTestId('editor').dataset.height).toBe('100%')
    expect(screen.queryByText('the class list')).toBeNull()
    // The keyboard stays in it, and the page behind doesn't scroll.
    screen.getByRole('button', { name: 'the chat behind', hidden: true }).focus()
    expect(dialog).toContainElement(document.activeElement as HTMLElement)
    expect(document.body.style.overflow).toBe('hidden')

    fireEvent.click(screen.getByRole('button', { name: 'Back to its place (Esc)' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByText('the class list')).toBeInTheDocument()
    expect(document.body.style.overflow).toBe('')
  })

  it('shrinks with Esc, and keeps an edit in progress', () => {
    show()
    fireEvent.click(screen.getByRole('button', { name: /Edit/ }))
    const editor = screen.getByTestId('editor')
    fireEvent.change(editor, { target: { value: 'print("changed")\n' } })
    fireEvent.click(screen.getByRole('button', { name: 'Full screen' }))
    // The same element, not a new editor: its draft and scroll position stay (review of PR #19).
    expect(screen.getByTestId('editor')).toBe(editor)
    expect(screen.getByRole('button', { name: /Save/ })).toBeEnabled()

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByTestId('editor')).toBe(editor)
    expect(editor).toHaveValue('print("changed")\n')
    expect(screen.getByRole('button', { name: /Save/ })).toBeEnabled()
  })

  it('lists the files beside the open one, and stays in full screen when another is chosen', () => {
    show()
    fireEvent.click(screen.getByRole('button', { name: 'Full screen' }))
    const dialog = screen.getByRole('dialog', { name: 'src/app.py' })
    expect(dialog).toContainElement(screen.getByRole('navigation', { name: 'Files' }))
    fireEvent.click(screen.getByRole('button', { name: 'src/models.py' }))
    expect(screen.getByRole('dialog', { name: 'src/models.py' })).toContainElement(
      screen.getByTestId('editor'),
    )
    expect(screen.getByTestId('editor')).toHaveValue('# src/models.py\n')
  })

  it('opens the chat beside the file, and closes it again', () => {
    show()
    expect(screen.queryByRole('button', { name: 'Chat' })).toBeNull() // only in full screen
    fireEvent.click(screen.getByRole('button', { name: 'Full screen' }))
    expect(screen.queryByRole('region', { name: 'Chat' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Chat' }))
    const dialog = screen.getByRole('dialog')
    expect(dialog).toContainElement(screen.getByRole('region', { name: 'Chat' }))
    expect(screen.getByText('the chat of code')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Chat' }))
    expect(screen.queryByRole('region', { name: 'Chat' })).toBeNull()
  })
})
