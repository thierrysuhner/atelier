import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { EditorBoundary } from './Editors'

describe('EditorBoundary', () => {
  it('keeps a failed editor in its own box, so the rest of the view still works', () => {
    let fail = true
    function Editor() {
      if (fail) throw new TypeError('Failed to fetch dynamically imported module: CodeEditor.tsx')
      return <p>the editor</p>
    }
    const onRetry = vi.fn(() => {
      fail = false
    })
    vi.spyOn(console, 'error').mockImplementation(() => {})
    render(
      <div>
        <EditorBoundary onRetry={onRetry}>
          <Editor />
        </EditorBoundary>
        <button type="button">Run</button>
      </div>,
    )
    expect(screen.getByRole('alert')).toHaveTextContent('The editor couldn’t be opened.')
    expect(screen.getByRole('button', { name: 'Run' })).toBeInTheDocument() // CI: it was gone

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(onRetry).toHaveBeenCalledOnce() // new lazy loads: React keeps a failed one
    expect(screen.getByText('the editor')).toBeInTheDocument()
  })
})
