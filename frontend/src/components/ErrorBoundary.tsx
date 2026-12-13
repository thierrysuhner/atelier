import { Component, type ErrorInfo, type ReactNode } from 'react'

import { Button } from '@/components/ui/button'

/**
 * One part of the screen that fails shows what went wrong, with Try again, instead of
 * taking the whole page down (R8). Found in the step 26 check: an error in the run's log
 * view left the page blank.
 */
export class ErrorBoundary extends Component<
  { label: string; children: ReactNode },
  { error: Error | null }
> {
  state = { error: null as Error | null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`${this.props.label} failed`, error, info.componentStack)
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div role="alert" className="space-y-3 rounded-2xl border border-destructive/30 bg-card p-5 text-sm">
        <p>
          <span className="font-medium">{this.props.label} couldn’t be shown.</span>{' '}
          <span className="text-muted-foreground">{this.state.error.message}</span>
        </p>
        <Button size="sm" variant="secondary" onClick={() => this.setState({ error: null })}>
          Try again
        </Button>
      </div>
    )
  }
}
