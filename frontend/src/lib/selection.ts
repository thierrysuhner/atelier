import { useSearchParams } from 'react-router'

/**
 * What the chat is about (`?element=`: a design element, a file, class, or method, a test)
 * and jumps (`?highlight=` in the diagrams, `?file=`/`?line=` in a file list). In the URL,
 * so reloads and the back button keep them.
 */
export function useSelection() {
  const [params, setParams] = useSearchParams()
  const set = (key: string, value: string | null) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    setParams(next, { replace: true })
  }
  return {
    element: params.get('element'),
    highlight: params.get('highlight'),
    setElement: (value: string | null) => set('element', value),
    setHighlight: (value: string | null) => set('highlight', value),
  }
}
