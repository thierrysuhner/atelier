import { type KeyboardEvent, type PointerEvent, useRef } from 'react'

/**
 * A vertical handle between two columns: drag it to change the left column's width, or
 * use the arrow keys (Shift for bigger steps). Double-click resets it.
 */
export function ResizeHandle({
  width,
  onWidth,
  min,
  max,
  initial,
  label,
}: {
  width: number
  onWidth: (width: number) => void
  min: number
  max: number
  initial: number
  label: string
}) {
  const start = useRef<{ x: number; width: number } | null>(null)
  const clamp = (value: number) => Math.round(Math.min(max, Math.max(min, value)))

  function down(event: PointerEvent<HTMLDivElement>) {
    event.currentTarget.setPointerCapture(event.pointerId)
    start.current = { x: event.clientX, width }
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
  }
  function move(event: PointerEvent<HTMLDivElement>) {
    if (start.current) onWidth(clamp(start.current.width + event.clientX - start.current.x))
  }
  function up() {
    start.current = null
    document.body.style.cursor = ''
    document.body.style.userSelect = ''
  }
  function key(event: KeyboardEvent<HTMLDivElement>) {
    const step = event.shiftKey ? 64 : 16
    if (event.key === 'ArrowLeft') onWidth(clamp(width - step))
    else if (event.key === 'ArrowRight') onWidth(clamp(width + step))
    else if (event.key === 'Home') onWidth(min)
    else if (event.key === 'End') onWidth(max)
    else return
    event.preventDefault()
  }

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={width}
      aria-valuemin={min}
      aria-valuemax={max}
      tabIndex={0}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={up}
      onKeyDown={key}
      onDoubleClick={() => onWidth(initial)}
      title="Drag to change the width (double-click: back to the default)"
      className="group hidden cursor-col-resize touch-none items-center justify-center outline-none lg:flex"
    >
      <span className="h-12 w-1 rounded-full bg-border transition group-hover:bg-brand group-focus-visible:bg-brand" />
    </div>
  )
}
