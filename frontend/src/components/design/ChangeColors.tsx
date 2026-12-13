import { CHANGE_COLORS, type ChangeKind, kindOf } from '@/lib/change-colors'
import { cn } from '@/lib/utils'

/** The legend and the change lists for a change's diagrams (step 60). */
function Swatch({ kind, className }: { kind: ChangeKind; className?: string }) {
  return (
    <span
      aria-hidden
      className={cn('inline-block size-2.5 shrink-0 rounded-sm border border-black/20', className)}
      style={{ backgroundColor: CHANGE_COLORS[kind] }}
    />
  )
}

export function ChangeLegend() {
  return (
    <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
      <span>In the diagrams:</span>
      <span className="inline-flex items-center gap-1">
        <Swatch kind="added" /> added (after)
      </span>
      <span className="inline-flex items-center gap-1">
        <Swatch kind="changed" /> changed
      </span>
      <span className="inline-flex items-center gap-1">
        <Swatch kind="removed" /> removed (before)
      </span>
    </p>
  )
}

/** The design diff's lines for one diagram, each with the color it has in the diagrams. */
export function ChangeList({ changes, className }: { changes: string[]; className?: string }) {
  return (
    <ul className={cn('space-y-0.5', className)}>
      {changes.map((change) => {
        const kind = kindOf(change)
        return (
          <li key={change} className="flex items-start gap-2">
            {kind ? (
              <Swatch kind={kind} className="mt-1" />
            ) : (
              <span aria-hidden className="size-2.5 shrink-0" />
            )}
            <span>{change}</span>
          </li>
        )
      })}
    </ul>
  )
}
