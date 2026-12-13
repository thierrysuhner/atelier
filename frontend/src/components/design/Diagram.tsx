import { Maximize, Maximize2, Minimize, Minus, Plus } from 'lucide-react'
import { useRef, useState } from 'react'
import { type ReactZoomPanPinchRef, TransformComponent, TransformWrapper } from 'react-zoom-pan-pinch'

import { Button } from '@/components/ui/button'
import { EXPANDED_CLASSES, useExpanded } from '@/lib/expanded'
import { cn } from '@/lib/utils'

export interface RenderedDiagram {
  kind: string
  key: string
  title: string
  puml: string
  svg: string | null
  error: string | null
  error_line: number | null
}

/**
 * A rendered diagram with zoom and pan. The SVG is shown as an image, so nothing in it can
 * run in the page (its text comes from the model); without a picture, the PlantUML source.
 */
export function Diagram({ diagram, height = 560 }: { diagram: RenderedDiagram; height?: number }) {
  const [source, setSource] = useState(!diagram.svg)
  const zoom = useRef<ReactZoomPanPinchRef>(null)
  const box = useRef<HTMLDivElement>(null)
  const image = useRef<HTMLImageElement>(null)

  // The whole diagram in the box: large diagrams start zoomed out, small ones at full size.
  function fit() {
    const frame = box.current
    const picture = image.current
    if (!frame || !picture?.naturalWidth) return
    const scale = Math.min(
      1,
      (frame.clientWidth - 24) / picture.naturalWidth,
      (frame.clientHeight - 24) / picture.naturalHeight,
    )
    zoom.current?.centerView(scale, 0)
  }
  const [expanded, setExpanded] = useExpanded(fit)
  return (
    <div className="space-y-2">
      {diagram.svg && !source ? (
        <TransformWrapper ref={zoom} minScale={0.1} maxScale={6} centerOnInit limitToBounds={false}>
          {({ zoomIn, zoomOut }) => (
            <div
              ref={box}
              className={cn(
                'relative overflow-hidden rounded-xl border bg-white',
                expanded && EXPANDED_CLASSES,
              )}
              style={expanded ? undefined : { height }}
              role={expanded ? 'dialog' : undefined}
              aria-label={expanded ? diagram.title : undefined}
            >
              <div className="absolute right-2 top-2 z-10 flex gap-1">
                <Button size="icon-sm" variant="secondary" aria-label="Zoom in" onClick={() => zoomIn()}>
                  <Plus />
                </Button>
                <Button size="icon-sm" variant="secondary" aria-label="Zoom out" onClick={() => zoomOut()}>
                  <Minus />
                </Button>
                <Button size="icon-sm" variant="secondary" aria-label="Fit" onClick={fit}>
                  <Maximize2 />
                </Button>
                <Button
                  size="icon-sm"
                  variant="secondary"
                  aria-label={expanded ? 'Back to its place (Esc)' : 'Full screen'}
                  title={expanded ? 'Back to its place (Esc)' : 'Full screen'}
                  onClick={() => setExpanded(!expanded)}
                >
                  {expanded ? <Minimize /> : <Maximize />}
                </Button>
              </div>
              <TransformComponent wrapperStyle={{ width: '100%', height: '100%' }}>
                <img
                  ref={image}
                  onLoad={fit}
                  src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(diagram.svg ?? '')}`}
                  alt={diagram.title}
                  className="max-w-none"
                />
              </TransformComponent>
            </div>
          )}
        </TransformWrapper>
      ) : (
        <>
          {diagram.error && (
            <p className="text-sm text-destructive">
              This diagram can’t be drawn: {diagram.error}
              {diagram.error_line ? ` (line ${diagram.error_line} of the source)` : ''}
            </p>
          )}
          <pre className="max-h-96 overflow-auto rounded-xl bg-background p-3 font-mono text-xs">
            {diagram.puml
              .split('\n')
              .map((line, index) => `${String(index + 1).padStart(3)}  ${line}`)
              .join('\n')}
          </pre>
        </>
      )}
      {diagram.svg && (
        <button
          type="button"
          className="text-xs text-muted-foreground underline-offset-4 hover:underline"
          onClick={() => setSource(!source)}
        >
          {source ? 'Show the diagram' : 'Show the PlantUML source'}
        </button>
      )}
    </div>
  )
}
