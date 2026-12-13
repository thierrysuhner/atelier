import { useEffect, useRef, useState } from 'react'

/** The classes of a view that fills the window (above everything, with a margin). */
export const EXPANDED_CLASSES = 'fixed inset-4 z-50 shadow-2xl'

/**
 * A view (a diagram, the trace graph) that can fill the window, at the developer's request
 * (2026-12-11). Escape closes it. `after` runs once the new size is laid out, to fit the
 * picture again.
 */
export function useExpanded(after?: () => void) {
  const [expanded, setExpanded] = useState(false)
  // The latest `after`, also for the Escape listener (it is made once per opening).
  const latest = useRef(after)
  useEffect(() => {
    latest.current = after
  })

  function change(value: boolean) {
    setExpanded(value)
    // Two frames: React renders the new classes, then the browser lays them out.
    requestAnimationFrame(() => requestAnimationFrame(() => latest.current?.()))
  }

  useEffect(() => {
    if (!expanded) return
    // Through change, so the picture is fitted again after Escape too (review of PR #16).
    const close = (event: KeyboardEvent) => {
      if (event.key === 'Escape') change(false)
    }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [expanded])

  return [expanded, change] as const
}
