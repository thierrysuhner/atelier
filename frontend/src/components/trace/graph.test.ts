import { describe, expect, it } from 'vitest'

import { KINDS, visibleGraph } from './TraceGraph'

const node = (id: string, kind: string) => ({
  id,
  kind,
  label: id,
  file: null,
  line: null,
  result: null,
  stale: null,
  gap: null,
  order: 0,
})

const data = {
  nodes: [
    node('REQ-001', 'requirement'),
    node('class:Loan', 'class'),
    node('method:Loan.pay', 'method'),
    node('test:t.py::test_pay', 'test'),
  ],
  edges: [
    { source: 'method:Loan.pay', target: 'class:Loan', type: 'part_of' },
    { source: 'method:Loan.pay', target: 'REQ-001', type: 'specifies' },
    { source: 'REQ-001', target: 'test:t.py::test_pay', type: 'tested_by' },
  ],
}

describe('visibleGraph', () => {
  const all = new Set(KINDS.map((k) => k.kind))
  it('shows everything when nothing is folded', () => {
    const graph = visibleGraph(data, all, false)
    expect(graph.nodes).toHaveLength(4)
    expect(graph.edges).toHaveLength(3)
  })
  it('folds methods into their class, keeping their links', () => {
    const graph = visibleGraph(data, all, true)
    expect(graph.nodes.map((n) => n.id)).not.toContain('method:Loan.pay')
    expect(graph.edges).toContainEqual({ source: 'class:Loan', target: 'REQ-001', type: 'specifies' })
    expect(graph.edges.some((e) => e.source === e.target)).toBe(false) // no loop from part_of
  })
  it('leaves out the kinds that are switched off, and their edges', () => {
    const graph = visibleGraph(data, new Set(['requirement', 'test']), false)
    expect(graph.nodes.map((n) => n.id)).toEqual(['REQ-001', 'test:t.py::test_pay'])
    expect(graph.edges).toEqual([{ source: 'REQ-001', target: 'test:t.py::test_pay', type: 'tested_by' }])
  })
})
