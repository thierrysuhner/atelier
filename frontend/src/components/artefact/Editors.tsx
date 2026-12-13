import { Component, lazy, Suspense, useState, type ReactNode } from 'react'

import type { CodeEditor as CodeEditorType, FileDiff as FileDiffType } from '@/components/artefact/CodeEditor'
import { Button } from '@/components/ui/button'
import { importWithRetry } from '@/lib/retry'

// Monaco is most of the bundle: it loads the first time an editor is shown, not with the page.
function lazyEditors() {
  const load = () => importWithRetry(() => import('@/components/artefact/CodeEditor'))
  return {
    CodeEditor: lazy(() => load().then((m) => ({ default: m.CodeEditor }))),
    FileDiff: lazy(() => load().then((m) => ({ default: m.FileDiff }))),
  }
}

// React's lazy() keeps a failed load: Try again needs new ones (found in CI, see retry.ts).
// Each editor keeps the ones it started with, so a Try again elsewhere doesn't rebuild an
// editor that loaded fine (Monaco would lose its scroll position and undo history; review
// of PR #8). Editors opened later start from the newest.
let latest = lazyEditors()

function useEditors() {
  const [editors, setEditors] = useState(() => latest)
  // In the parent, not in the error box: the box only re-renders the element it was given,
  // which still holds the failed component (found by the Playwright check, review of PR #8).
  const retry = () => {
    latest = lazyEditors()
    setEditors(latest)
  }
  return [editors, retry] as const
}

function Loading({ height }: { height?: number | string }) {
  return (
    <div
      className="flex items-center justify-center rounded-xl border bg-background text-xs text-muted-foreground"
      style={{ height: height ?? 480 }}
    >
      Opening the editor …
    </div>
  )
}

/**
 * An editor that can't be loaded shows that in its own box, with Try again, and leaves the
 * rest of the view working. Found in CI: it took the whole Deployment tab down, Run panel
 * included.
 */
export class EditorBoundary extends Component<
  { height?: number | string; onRetry: () => void; children: ReactNode },
  { error: Error | null }
> {
  state = { error: null as Error | null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div
        role="alert"
        className="flex flex-col items-center justify-center gap-3 rounded-xl border border-destructive/30 bg-background p-4 text-center text-xs"
        style={{ height: this.props.height ?? 480 }}
      >
        <p>
          <span className="font-medium">The editor couldn’t be opened.</span>{' '}
          <span className="text-muted-foreground">{this.state.error.message}</span>
        </p>
        <Button
          size="sm"
          variant="secondary"
          onClick={() => {
            this.props.onRetry()
            this.setState({ error: null })
          }}
        >
          Try again
        </Button>
      </div>
    )
  }
}

export function CodeEditor(props: Parameters<typeof CodeEditorType>[0]) {
  const [editors, retry] = useEditors()
  return (
    <EditorBoundary height={props.height} onRetry={retry}>
      <Suspense fallback={<Loading height={props.height} />}>
        <editors.CodeEditor {...props} />
      </Suspense>
    </EditorBoundary>
  )
}

export function FileDiff(props: Parameters<typeof FileDiffType>[0]) {
  const [editors, retry] = useEditors()
  return (
    <EditorBoundary height={props.height ?? 360} onRetry={retry}>
      <Suspense fallback={<Loading height={props.height ?? 360} />}>
        <editors.FileDiff {...props} />
      </Suspense>
    </EditorBoundary>
  )
}
