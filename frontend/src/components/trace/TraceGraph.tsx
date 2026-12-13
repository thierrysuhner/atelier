import { useQuery } from '@tanstack/react-query'
import cytoscape, { type Core, type ElementDefinition } from 'cytoscape'
import elk from 'cytoscape-elk'
import {
  CodeXml,
  Crosshair,
  Expand,
  Maximize,
  MessageSquare,
  Minimize,
  Search,
  Shapes,
  Waypoints,
  X,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api, projectPath } from '@/lib/api'
import { EXPANDED_CLASSES, useExpanded } from '@/lib/expanded'
import { keys } from '@/lib/queries'
import { useSelection } from '@/lib/selection'
import { useTheme } from '@/lib/theme-context'
import { cn } from '@/lib/utils'

cytoscape.use(elk)

export interface GraphNode {
  id: string
  kind: string
  label: string
  file: string | null
  line: number | null
  result: string | null
  stale: string | null
  gap: string | null
  order: number
}

interface GraphData {
  nodes: GraphNode[]
  edges: { source: string; target: string; type: string }[]
  focus: string | null
  tests_current: boolean
  gaps: string[]
}

export const KINDS: { kind: string; label: string }[] = [
  { kind: 'requirement', label: 'Requirements' },
  { kind: 'criterion', label: 'Criteria' },
  { kind: 'use_case', label: 'Use cases' },
  { kind: 'scenario', label: 'Scenarios' },
  { kind: 'activity', label: 'Activities' },
  { kind: 'endpoint', label: 'Endpoints' },
  { kind: 'class', label: 'Classes' },
  { kind: 'method', label: 'Methods' },
  { kind: 'file', label: 'Files' },
  { kind: 'test', label: 'Tests' },
  { kind: 'component', label: 'Components' },
  { kind: 'deploy', label: 'Deployment' },
]

const DIAGRAM_OF: Record<string, string> = {
  use_case: 'use case',
  class: 'class',
  method: 'class',
  scenario: 'sequence',
  activity: 'activity',
  endpoint: 'component',
  component: 'component',
  deploy: 'deployment',
}

/** Which nodes to show: methods folded into their class, and only the chosen kinds. */
export function visibleGraph(
  data: Pick<GraphData, 'nodes' | 'edges'>,
  shown: Set<string>,
  foldMethods: boolean,
): { nodes: GraphNode[]; edges: { source: string; target: string; type: string }[] } {
  const classOf = new Map<string, string>()
  if (foldMethods) {
    for (const edge of data.edges) {
      if (edge.type === 'part_of' && edge.source.startsWith('method:') && edge.target.startsWith('class:')) {
        classOf.set(edge.source, edge.target)
      }
    }
  }
  const nodes = data.nodes.filter((n) => shown.has(n.kind) && !(foldMethods && n.kind === 'method'))
  const ids = new Set(nodes.map((n) => n.id))
  const seen = new Set<string>()
  const edges = []
  for (const edge of data.edges) {
    const source = classOf.get(edge.source) ?? edge.source
    const target = classOf.get(edge.target) ?? edge.target
    const key = `${source}|${target}|${edge.type}`
    if (source === target || !ids.has(source) || !ids.has(target) || seen.has(key)) continue
    seen.add(key)
    edges.push({ source, target, type: edge.type })
  }
  return { nodes, edges }
}

/**
 * The trace graph (step 25, C5): requirements on the left, what is built from them to the
 * right. Click an element to see where it is and jump there; "What would a change reach?"
 * marks everything that may need updating (R9). Stale elements are orange, tests green or
 * red, criteria without a test have a red border.
 */
export function TraceGraph({
  name,
  requirements,
}: {
  name: string
  requirements: { id: string; title: string }[]
}) {
  const [focus, setFocus] = useState<string | null>(requirements[0]?.id ?? null)
  const [shown, setShown] = useState(() => new Set(KINDS.map((k) => k.kind)))
  const [foldMethods, setFoldMethods] = useState(true) // many methods make the graph unreadable
  const [selected, setSelected] = useState<string | null>(null)
  const [reached, setReached] = useState<string[] | null>(null)
  const [query, setQuery] = useState('')
  const graph = useQuery({
    queryKey: keys.part(name, `trace-graph:${focus ?? ''}`),
    queryFn: () =>
      api.get<GraphData>(
        projectPath(name, `/trace/graph${focus ? `?focus=${encodeURIComponent(focus)}` : ''}`),
      ),
  })
  const visible = useMemo(
    () => (graph.data ? visibleGraph(graph.data, shown, foldMethods) : null),
    [graph.data, shown, foldMethods],
  )
  const node = graph.data?.nodes.find((n) => n.id === selected) ?? null

  async function showImpact(id: string) {
    const answer = await api.get<{ all: string[] }>(
      projectPath(name, `/trace/impact?node=${encodeURIComponent(id)}`),
    )
    setReached(answer.all)
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="Show the graph of"
          value={focus ?? ''}
          onChange={(e) => {
            setFocus(e.target.value || null)
            setSelected(null)
            setReached(null)
          }}
          className="h-9 max-w-80 rounded-full border bg-background px-3 text-sm"
        >
          {requirements.map((r) => (
            <option key={r.id} value={r.id}>
              {r.id} — {r.title}
            </option>
          ))}
          <option value="">The whole project</option>
          {focus && !requirements.some((r) => r.id === focus) && <option value={focus}>{focus}</option>}
        </select>
        <label className="relative">
          <Search className="pointer-events-none absolute left-3 top-2.5 size-4 text-muted-foreground" />
          <Input
            aria-label="Find an element"
            placeholder="Find an element …"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              // Enter selects the first match: its details, jumps, and what a change reaches.
              if (e.key !== 'Enter') return
              const text = query.trim().toLowerCase()
              const match = visible?.nodes.find((n) => `${n.id} ${n.label}`.toLowerCase().includes(text))
              if (text && match) {
                setSelected(match.id)
                setReached(null)
              }
            }}
            className="h-9 w-56 rounded-full bg-background pl-9"
          />
        </label>
        <label className="flex items-center gap-1.5 text-xs">
          <input type="checkbox" checked={foldMethods} onChange={(e) => setFoldMethods(e.target.checked)} />
          Fold methods into their class
        </label>
        {reached && (
          <Button size="xs" variant="ghost" onClick={() => setReached(null)}>
            <X /> Clear what a change would reach
          </Button>
        )}
      </div>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Kinds of elements">
        {KINDS.map(({ kind, label }) => (
          <button
            key={kind}
            type="button"
            aria-pressed={shown.has(kind)}
            onClick={() => {
              const next = new Set(shown)
              if (next.has(kind)) next.delete(kind)
              else next.add(kind)
              setShown(next)
            }}
            className={cn(
              'rounded-full border px-2.5 py-0.5 text-xs transition',
              shown.has(kind) ? 'bg-primary text-primary-foreground' : 'bg-card text-muted-foreground',
            )}
          >
            {label}
          </button>
        ))}
      </div>
      {graph.error && <p className="text-sm text-destructive">{graph.error.message}</p>}
      <div className="grid gap-3 xl:grid-cols-[1fr_300px]">
        <GraphCanvas
          focus={focus}
          nodes={visible?.nodes ?? []}
          edges={visible?.edges ?? []}
          selected={selected}
          reached={reached}
          query={query}
          onSelect={(id) => {
            setSelected(id)
            setReached(null)
          }}
        />
        <aside aria-label="Element" className="rounded-2xl bg-card p-4 text-sm">
          {node ? (
            <NodeDetails
              name={name}
              node={node}
              testsCurrent={graph.data?.tests_current ?? false}
              reached={reached}
              onFocus={() => {
                setFocus(node.id)
                setReached(null)
              }}
              onImpact={() => void showImpact(node.id)}
            />
          ) : (
            <p className="text-muted-foreground">
              Click an element to see where it is, jump there, or see what a change to it would reach.
            </p>
          )}
          <Legend />
        </aside>
      </div>
    </div>
  )
}

function NodeDetails({
  name,
  node,
  testsCurrent,
  reached,
  onFocus,
  onImpact,
}: {
  name: string
  node: GraphNode
  testsCurrent: boolean
  reached: string[] | null
  onFocus: () => void
  onImpact: () => void
}) {
  const { setElement } = useSelection()
  const view = node.kind === 'test' ? 'tests' : 'code'
  const diagram = DIAGRAM_OF[node.kind]
  const askable = [
    'use_case',
    'class',
    'method',
    'scenario',
    'activity',
    'component',
    'deploy',
    'file',
    'test',
  ].includes(node.kind)
  return (
    <div className="space-y-3">
      <div>
        <div className="text-xs text-muted-foreground">
          {KINDS.find((k) => k.kind === node.kind)?.label ?? node.kind}
        </div>
        <div className="font-medium break-words">{node.label}</div>
        <code className="font-mono text-xs break-all text-muted-foreground">{node.id}</code>
      </div>
      {node.file && (
        <p className="text-xs">
          {node.file}
          {node.line ? `:${node.line}` : ''}
        </p>
      )}
      {node.result && (
        <p
          className={cn(
            'text-xs',
            node.result === 'passed'
              ? 'text-success'
              : node.result === 'skipped'
                ? 'text-muted-foreground'
                : 'text-destructive',
          )}
        >
          Last run: {node.result}
          {!testsCurrent && ' (of an earlier version)'}
        </p>
      )}
      {node.stale && <p className="text-xs text-warning">{node.stale}</p>}
      {node.gap && <p className="text-xs text-destructive">{node.gap}</p>}
      <div className="flex flex-wrap gap-1.5">
        <Button size="xs" variant="secondary" onClick={onFocus}>
          <Crosshair /> Focus on it
        </Button>
        <Button size="xs" variant="secondary" onClick={onImpact}>
          <Waypoints /> What would a change reach?
        </Button>
        {diagram && (
          <Button asChild size="xs" variant="ghost">
            <Link
              to={`/projects/${name}/design?highlight=${encodeURIComponent(node.id)}`}
              title={`Opens the ${diagram} diagram with it highlighted`}
            >
              <Shapes /> Diagram
            </Link>
          </Button>
        )}
        {node.file && (
          <Button asChild size="xs" variant="ghost">
            <Link
              to={`/projects/${name}/${view}?file=${encodeURIComponent(node.file)}${node.line ? `&line=${node.line}` : ''}`}
            >
              <CodeXml /> Open
            </Link>
          </Button>
        )}
        {askable && (
          <Button size="xs" variant="ghost" onClick={() => setElement(node.id)}>
            <MessageSquare /> Ask about it
          </Button>
        )}
      </div>
      {reached && (
        <p className="text-xs">
          A change would reach <strong>{reached.length}</strong> element(s), marked in the graph.
        </p>
      )}
    </div>
  )
}

function Legend() {
  return (
    <ul className="mt-4 space-y-1 border-t pt-3 text-xs text-muted-foreground">
      <li>
        <span className="mr-1.5 inline-block size-2.5 rounded-full border-2 border-warning" />
        stale (changed, or built from a change)
      </li>
      <li>
        <span className="mr-1.5 inline-block size-2.5 rounded-full border-2 border-destructive" />a gap (e.g.
        a criterion without a test)
      </li>
      <li>
        <span className="mr-1.5 inline-block size-2.5 rounded-full bg-success" />
        test passed, <span className="mx-1 inline-block size-2.5 rounded-full bg-destructive" />
        failed
      </li>
      <li>
        <span className="mr-1.5 inline-block size-2.5 rounded-full bg-brand" />
        reached by a change
      </li>
    </ul>
  )
}

const SHAPE: Record<string, string> = {
  requirement: 'round-rectangle',
  criterion: 'round-rectangle',
  use_case: 'ellipse',
  scenario: 'round-tag',
  activity: 'round-tag',
  endpoint: 'tag',
  class: 'rectangle',
  method: 'round-rectangle',
  file: 'rectangle',
  test: 'round-diamond',
  component: 'round-hexagon',
  deploy: 'barrel',
}

function cssVar(name: string): string {
  const probe = document.createElement('span')
  probe.style.color = `var(${name})`
  document.body.appendChild(probe)
  const value = getComputedStyle(probe).color
  probe.remove()
  return value
}

/** Cytoscape with ELK's layered layout: one column per kind, left to right. */
function GraphCanvas({
  focus,
  nodes,
  edges,
  selected,
  reached,
  query,
  onSelect,
}: {
  focus: string | null
  nodes: GraphNode[]
  edges: { source: string; target: string; type: string }[]
  selected: string | null
  reached: string[] | null
  query: string
  onSelect: (id: string | null) => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const cy = useRef<Core | null>(null)
  // The graph keeps its zoom when the box changes size; after full screen, it is fitted.
  const [expanded, setExpanded] = useExpanded(() => {
    cy.current?.resize()
    cy.current?.fit(undefined, 30)
  })
  const { theme } = useTheme()
  const select = useRef(onSelect)
  select.current = onSelect

  useEffect(() => {
    if (!box.current) return
    const colors = {
      text: cssVar('--foreground'),
      muted: cssVar('--muted-foreground'),
      card: cssVar('--background'),
      border: cssVar('--border'),
      brand: cssVar('--brand'),
      warning: cssVar('--warning'),
      destructive: cssVar('--destructive'),
      success: cssVar('--success'),
    }
    const elements: ElementDefinition[] = [
      ...nodes.map((n) => ({
        data: {
          id: n.id,
          label: n.label.length > 42 ? `${n.label.slice(0, 40)}…` : n.label,
          kind: n.kind,
          order: n.order,
        },
        classes: [
          n.kind,
          n.stale ? 'stale' : '',
          n.gap ? 'gap' : '',
          n.result === 'passed' ? 'passed' : n.result && n.result !== 'skipped' ? 'failed' : '',
        ].join(' '),
      })),
      ...edges.map((e) => ({
        data: { id: `${e.source}|${e.target}|${e.type}`, source: e.source, target: e.target, type: e.type },
      })),
    ]
    // Each graph in its own element: ELK lays out asynchronously, and a graph destroyed
    // before its layout ends made cytoscape-elk throw (found in the step 26 check). The old
    // one leaves the page at once and is destroyed when its layout is done.
    const mount = document.createElement('div')
    mount.style.position = 'absolute'
    mount.style.inset = '0'
    box.current.appendChild(mount)
    let laidOut = false
    const instance = cytoscape({
      container: mount,
      elements,
      wheelSensitivity: 0.3,
      minZoom: 0.15,
      maxZoom: 3,
      style: [
        {
          selector: 'node',
          style: {
            label: 'data(label)',
            'font-family': 'Geist Variable, ui-sans-serif, sans-serif',
            'font-size': 11,
            color: colors.text,
            'text-valign': 'center',
            'text-halign': 'center',
            'text-wrap': 'wrap',
            'text-max-width': '140px',
            width: 'label',
            height: 'label',
            padding: '8px',
            shape: (node: cytoscape.NodeSingular) => SHAPE[node.data('kind')] ?? 'round-rectangle',
            'background-color': colors.card,
            'border-width': 1.5,
            'border-color': colors.muted,
            'border-opacity': 0.45,
          } as cytoscape.Css.Node,
        },
        { selector: 'node.requirement', style: { 'font-weight': 600 } },
        {
          selector: 'node.stale',
          style: { 'border-color': colors.warning, 'border-width': 2.5, 'border-opacity': 1 },
        },
        {
          selector: 'node.gap',
          style: { 'border-color': colors.destructive, 'border-width': 2.5, 'border-opacity': 1 },
        },
        { selector: 'node.passed', style: { 'background-color': colors.success, color: '#fff' } },
        { selector: 'node.failed', style: { 'background-color': colors.destructive, color: '#fff' } },
        {
          selector: 'node.reached',
          style: { 'background-color': colors.brand, color: '#fff', 'border-color': colors.brand },
        },
        { selector: 'node.match', style: { 'border-color': colors.brand, 'border-width': 3 } },
        { selector: 'node:selected', style: { 'border-color': colors.text, 'border-width': 3 } },
        {
          selector: 'edge',
          style: {
            width: 1,
            'line-color': colors.border,
            'curve-style': 'bezier',
            'target-arrow-shape': 'triangle',
            'target-arrow-color': colors.border,
            'arrow-scale': 0.7,
          },
        },
        {
          selector: 'edge.near',
          style: { 'line-color': colors.muted, 'target-arrow-color': colors.muted, width: 1.5 },
        },
      ],
      layout: {
        name: 'elk',
        nodeLayoutOptions: (node: cytoscape.NodeSingular) => ({
          'elk.partitioning.partition': node.data('order'),
        }),
        elk: {
          algorithm: 'layered',
          'elk.direction': 'RIGHT',
          'elk.partitioning.activate': true,
          'elk.spacing.nodeNode': 12,
          'elk.layered.spacing.nodeNodeBetweenLayers': 36,
          'elk.layered.nodePlacement.strategy': 'BRANDES_KOEPF',
        },
      } as cytoscape.LayoutOptions,
    })
    // Readable from the start: if the whole graph only fits far zoomed out, start at a
    // readable zoom on the focused element (the button at the top right shows it all).
    instance.one('layoutstop', () => {
      if (instance.zoom() >= 0.7) return
      const start = instance.getElementById(focus ?? '')
      const anchor = start.nonempty() ? start : instance.nodes().first()
      const zoom = 0.8
      const all = instance.elements().boundingBox()
      instance.zoom(zoom)
      instance.pan({
        x: 24 - anchor.boundingBox().x1 * zoom, // the start at the left edge
        y: (box.current?.clientHeight ?? 620) / 2 - ((all.y1 + all.y2) / 2) * zoom, // the middle
      })
    })
    instance.one('layoutstop', () => {
      laidOut = true
    })
    instance.on('tap', 'node', (event) => select.current(event.target.id()))
    instance.on('tap', (event) => {
      if (event.target === instance) select.current(null)
    })
    cy.current = instance
    return () => {
      mount.remove()
      cy.current = null
      if (laidOut) instance.destroy()
      else instance.one('layoutstop', () => instance.destroy())
    }
  }, [nodes, edges, theme, focus])

  useEffect(() => {
    const instance = cy.current
    if (!instance) return
    instance.elements().removeClass('reached near')
    instance.nodes().unselect()
    for (const id of reached ?? []) instance.getElementById(id).addClass('reached')
    if (selected) {
      const node = instance.getElementById(selected)
      node.select()
      node.connectedEdges().addClass('near')
    }
  }, [selected, reached, nodes, edges, theme])

  useEffect(() => {
    const instance = cy.current
    if (!instance) return
    instance.nodes().removeClass('match')
    const text = query.trim().toLowerCase()
    if (!text) return
    const matches = instance
      .nodes()
      .filter((n) => `${n.id()} ${n.data('label')}`.toLowerCase().includes(text))
    matches.addClass('match')
    if (!matches.length) return
    // Centre on the matches without zooming in further than normal size: the neighbours
    // stay in view (found in the step 25 check: one match filled the whole canvas).
    const width = box.current?.clientWidth ?? 800
    const height = box.current?.clientHeight ?? 620
    const area = matches.boundingBox()
    const fits = Math.min(width / (area.w + 240), height / (area.h + 240))
    instance.animate({ zoom: Math.min(1, Math.max(0.35, fits)), center: { eles: matches }, duration: 250 })
  }, [query, nodes, edges, theme])

  return (
    <div className={cn('relative', expanded && EXPANDED_CLASSES)}>
      <div
        ref={box}
        data-testid="trace-graph"
        className={cn(
          'relative overflow-hidden rounded-2xl border bg-card',
          // Taller (2026-12-13): at least 720px (it was 620), and the window's height on a tall one.
          expanded ? 'h-full' : 'h-[max(720px,calc(100dvh-220px))]',
        )}
      />
      <div className="absolute right-3 top-3 flex gap-1">
        <Button
          size="icon-sm"
          variant="secondary"
          aria-label="Show the whole graph"
          onClick={() =>
            cy.current?.animate({ fit: { eles: cy.current.elements(), padding: 30 }, duration: 250 })
          }
        >
          <Expand />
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
      {nodes.length === 0 && (
        <p className="absolute inset-0 flex items-center justify-center text-sm text-muted-foreground">
          Nothing to show with these kinds.
        </p>
      )}
    </div>
  )
}
