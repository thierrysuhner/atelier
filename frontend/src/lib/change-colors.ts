/**
 * Step 60: the colors of a change in its diagrams before and after (the same as MARK_FILL in
 * app/core/diagrams.py): what it adds is green in the diagram after, what it removes red in
 * the diagram before, and what it changes yellow in both.
 */
export const CHANGE_COLORS = { added: '#C9EBC9', changed: '#FFE7A3', removed: '#F6C6C6' } as const
export type ChangeKind = keyof typeof CHANGE_COLORS

/** What a line of the design diff did: "class Loan added: in library" → added. */
export function kindOf(change: string): ChangeKind | null {
  const found = / (added|removed|changed|renamed)(?::|$)/.exec(change)
  if (!found) return null
  return found[1] === 'renamed' ? 'changed' : (found[1] as ChangeKind)
}
