import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, CodeXml, Shapes, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'

import { TraceGraph } from '@/components/trace/TraceGraph'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { api, projectPath } from '@/lib/api'
import { keys } from '@/lib/queries'

interface Item {
  id: string
  kind: string
  label: string
  file: string | null
  line: number | null
  result: string | null
  stale: string | null
  links: string[]
  diagram: string | null
  service?: string | null
}

interface Overview {
  language_note: string | null
  coverage: string[]
  requirements: { id: string; title: string }[]
  files: { path: string; classes: string[] }[]
  code_unreadable: boolean
}

interface RequirementChain {
  requirement: Item
  criteria: Item[]
  use_cases: Item[]
  scenarios: Item[]
  activities: Item[]
  endpoints?: Item[]
  classes: Item[]
  methods: Item[]
  tests: Item[]
  tests_current: boolean
  deployment: Item[]
  mutation?: {
    current: boolean
    criteria: Record<string, { caught: number; total: number; score: number | null }>
  } | null
}

interface CodeChain {
  elements: Item[]
  requirements: Item[]
  criteria: Item[]
  use_cases: Item[]
  tests: Item[]
  tests_current: boolean
}

const RESULT: Record<string, string> = { passed: '✅', failed: '❌', error: '❌', skipped: '⏭' }

/**
 * Trace (step 18, C5): from a requirement to the diagrams, the code, the tests, and the
 * deployment, and back from a code file, as an interactive graph (step 25) and as lists.
 * Each element jumps to where it is.
 */
export function TraceView({ name }: { name: string }) {
  const overview = useQuery({
    queryKey: keys.part(name, 'trace'),
    queryFn: () => api.get<Overview>(projectPath(name, '/trace')),
  })
  const [requirement, setRequirement] = useState<string | null>(null)
  const [file, setFile] = useState<string | null>(null)
  const [mode, setMode] = useState('graph')
  if (overview.error)
    return <p className="rounded-2xl bg-card p-5 text-sm text-destructive">{overview.error.message}</p>
  const data = overview.data
  if (!data) return null
  const chosen = requirement ?? data.requirements[0]?.id ?? null
  const openFile = file ?? data.files[0]?.path ?? null
  return (
    <div className="space-y-4">
      {data.language_note && (
        <p className="rounded-2xl bg-card p-4 text-sm text-warning">{data.language_note}</p>
      )}
      <details className="rounded-2xl bg-card p-5" open={data.coverage.length > 0}>
        <summary className="cursor-pointer text-sm">Coverage: {data.coverage.length} gap(s)</summary>
        <ul className="mt-2 space-y-1 text-sm text-warning">
          {data.coverage.map((gap) => (
            <li key={gap}>{gap}</li>
          ))}
        </ul>
      </details>
      {!data.requirements.length ? (
        <p className="text-sm text-muted-foreground">Nothing to trace yet: the requirements come first.</p>
      ) : (
        <Tabs value={mode} onValueChange={setMode}>
          <TabsList>
            <TabsTrigger value="graph">Graph</TabsTrigger>
            <TabsTrigger value="requirement">From a requirement</TabsTrigger>
            <TabsTrigger value="code">From the code</TabsTrigger>
          </TabsList>
          <TabsContent value="graph">
            <TraceGraph name={name} requirements={data.requirements} />
          </TabsContent>
          <TabsContent value="requirement" className="space-y-3">
            <select
              aria-label="Requirement"
              value={chosen ?? ''}
              onChange={(e) => setRequirement(e.target.value)}
              className="h-9 max-w-full rounded-full border bg-background px-3 text-sm"
            >
              {data.requirements.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.id} — {r.title}
                </option>
              ))}
            </select>
            {chosen && <FromRequirement name={name} requirement={chosen} />}
          </TabsContent>
          <TabsContent value="code" className="space-y-3">
            {!data.files.length ? (
              <p className="text-sm text-muted-foreground">
                {data.code_unreadable
                  ? 'The code can’t be read for tracing in this language (see the note above).'
                  : 'No code implements the design yet.'}
              </p>
            ) : (
              <>
                <select
                  aria-label="File or class"
                  value={openFile ?? ''}
                  onChange={(e) => setFile(e.target.value)}
                  className="h-9 max-w-full rounded-full border bg-background px-3 text-sm"
                >
                  {data.files.map((f) => (
                    <option key={f.path} value={f.path}>
                      {f.path}
                      {f.classes.length ? ` (${f.classes.join(', ')})` : ''}
                    </option>
                  ))}
                </select>
                {openFile && (
                  <FromCode
                    name={name}
                    path={openFile}
                    onTrace={(id) => {
                      setRequirement(id)
                      setMode('requirement')
                    }}
                  />
                )}
              </>
            )}
          </TabsContent>
        </Tabs>
      )}
    </div>
  )
}

function FromRequirement({ name, requirement }: { name: string; requirement: string }) {
  const chain = useQuery({
    queryKey: keys.part(name, `trace:${requirement}`),
    queryFn: () => api.get<RequirementChain>(projectPath(name, `/trace/requirements/${requirement}`)),
  })
  if (chain.error) return <p className="text-sm text-muted-foreground">{chain.error.message}</p>
  const data = chain.data
  if (!data) return null
  const results = Object.fromEntries(data.tests.map((t) => [t.id, t.result]))
  return (
    <div className="space-y-4 rounded-2xl bg-card p-5">
      <Stale item={data.requirement} />
      <Group title="Acceptance criteria" empty="">
        {data.criteria.map((item) => (
          <Row key={item.id} name={name} item={item}>
            <code className="font-mono text-xs">{item.id}</code> {item.label}
            <div className="text-xs text-muted-foreground">
              {item.links.length ? (
                item.links.map((t) => `${RESULT[results[t] ?? ''] ?? '○'} ${t.split('::').pop()}`).join(', ')
              ) : (
                <span className="text-warning">no test</span>
              )}
            </div>
            {data.mutation?.criteria[item.id] && (
              <div
                className="text-xs text-muted-foreground"
                title="Mutation testing: how many small changes to the code that implements it the tests noticed"
              >
                Mutants caught: {data.mutation.criteria[item.id].caught} of{' '}
                {data.mutation.criteria[item.id].total}
                {!data.mutation.current && ' (before the last change)'}
              </div>
            )}
          </Row>
        ))}
      </Group>
      <Group title="Use cases" empty="No use case covers it.">
        {data.use_cases.map((item) => (
          <Row key={item.id} name={name} item={item}>
            <code className="font-mono text-xs">{item.id}</code> {item.label}
          </Row>
        ))}
      </Group>
      {(data.scenarios.length > 0 || data.activities.length > 0) && (
        <Group title="Scenarios and activities" empty="">
          {[...data.scenarios, ...data.activities].map((item) => (
            <Row key={item.id} name={name} item={item}>
              <code className="font-mono text-xs">{item.id}</code> {item.label}
            </Row>
          ))}
        </Group>
      )}
      {(data.endpoints?.length ?? 0) > 0 && (
        <Group title="Endpoints (API contract)" empty="">
          {data.endpoints!.map((item) => (
            <Row key={item.id} name={name} item={item}>
              <code className="font-mono text-xs">{item.id}</code>{' '}
              <code className="text-xs">{item.label}</code>
            </Row>
          ))}
        </Group>
      )}
      <Group title="Design and code" empty="No class implements it yet.">
        {data.classes.map((cls) => (
          <div key={cls.id} className="space-y-1">
            <Row name={name} item={cls}>
              Class <strong>{cls.label}</strong>
              {cls.file && cls.line ? (
                <span className="text-xs text-muted-foreground">
                  {' '}
                  | {cls.file}:{cls.line}
                </span>
              ) : null}
            </Row>
            {data.methods
              .filter((m) => m.id.startsWith(`method:${cls.id.slice(6)}.`))
              .map((method) => (
                <div key={method.id} className="pl-5">
                  <Row name={name} item={method}>
                    <code className="font-mono text-xs">{method.label}()</code>
                    <span className="text-xs text-muted-foreground">
                      {method.file ? ` | ${method.file}:${method.line}` : ' | not in the code'}
                    </span>
                  </Row>
                </div>
              ))}
          </div>
        ))}
      </Group>
      <Tests name={name} tests={data.tests} current={data.tests_current} />
      <Group title="Deployment" empty="Not on a deployment node.">
        {data.deployment.map((item) => (
          <Row key={item.id} name={name} item={item}>
            Node <strong>{item.label}</strong>
            {item.service && (
              <span className="text-xs text-muted-foreground"> | compose service {item.service}</span>
            )}
          </Row>
        ))}
      </Group>
    </div>
  )
}

function FromCode({ name, path, onTrace }: { name: string; path: string; onTrace: (id: string) => void }) {
  const chain = useQuery({
    queryKey: keys.part(name, `trace-file:${path}`),
    queryFn: () => api.get<CodeChain>(projectPath(name, `/trace/files?path=${encodeURIComponent(path)}`)),
  })
  const data = chain.data
  if (!data) return null
  return (
    <div className="space-y-4 rounded-2xl bg-card p-5">
      <Group title="In this file" empty="">
        {data.elements.map((item) => (
          <Row key={item.id} name={name} item={item}>
            {item.kind === 'class' ? (
              <>
                Class <strong>{item.label}</strong>
              </>
            ) : (
              <code className="pl-4 font-mono text-xs">{item.label}()</code>
            )}
            {item.line ? <span className="text-xs text-muted-foreground">, line {item.line}</span> : null}
          </Row>
        ))}
      </Group>
      <Group
        title="Comes from these requirements"
        empty="No requirement leads to it (is it linked to a use case?)."
      >
        {data.requirements.map((item) => (
          <div key={item.id} className="flex flex-wrap items-center gap-2 text-sm">
            <code className="font-mono text-xs">{item.id}</code> {item.label}
            <Button size="xs" variant="ghost" onClick={() => onTrace(item.id)}>
              Trace it
            </Button>
            <Stale item={item} />
          </div>
        ))}
      </Group>
      {data.criteria.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Acceptance criteria: {data.criteria.map((c) => c.id).join(', ')}
        </p>
      )}
      {data.use_cases.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Use cases: {data.use_cases.map((u) => `${u.id} ${u.label}`).join(', ')}
        </p>
      )}
      <Tests name={name} tests={data.tests} current={data.tests_current} />
    </div>
  )
}

function Tests({ name, tests, current }: { name: string; tests: Item[]; current: boolean }) {
  return (
    <Group title="Tests" empty="No test verifies it yet.">
      {!current && tests.length > 0 && (
        <p className="text-xs text-muted-foreground">
          The last test run is of an earlier version: run the tests again.
        </p>
      )}
      {tests.map((item) => (
        <Row key={item.id} name={name} item={item}>
          {RESULT[item.result ?? ''] ?? '○'}{' '}
          <code className="font-mono text-xs">{item.id.replace('test:', '')}</code>
          {!item.result && <span className="text-xs text-muted-foreground"> (not run yet)</span>}
        </Row>
      ))}
    </Group>
  )
}

function Group({ title, empty, children }: { title: string; empty: string; children: React.ReactNode }) {
  const has = Array.isArray(children) ? children.flat().filter(Boolean).length > 0 : Boolean(children)
  return (
    <div className="space-y-1.5">
      <h3 className="text-sm font-medium">{title}</h3>
      {has ? children : empty && <p className="text-xs text-muted-foreground">{empty}</p>}
    </div>
  )
}

/** One element, with its jumps: to its diagram (highlighted) and to its code or test line. */
function Row({ name, item, children }: { name: string; item: Item; children: React.ReactNode }) {
  const view = item.kind === 'test' ? 'tests' : 'code'
  return (
    <div className="space-y-0.5">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <div className="min-w-0 flex-1">{children}</div>
        {item.diagram && (
          <Button asChild size="xs" variant="ghost">
            <Link
              to={`/projects/${name}/design?highlight=${encodeURIComponent(item.id)}`}
              title={`Opens the ${item.diagram.replace('_', ' ')} diagram with it highlighted`}
            >
              <Shapes /> Diagram
            </Link>
          </Button>
        )}
        {item.file && (
          <Button asChild size="xs" variant="ghost">
            <Link
              to={`/projects/${name}/${view}?file=${encodeURIComponent(item.file)}${item.line ? `&line=${item.line}` : ''}`}
              title={`Opens ${item.file}${item.line ? `:${item.line}` : ''}`}
            >
              <CodeXml /> Open <ArrowUpRight />
            </Link>
          </Button>
        )}
      </div>
      <Stale item={item} />
    </div>
  )
}

function Stale({ item }: { item: Item }) {
  if (!item.stale) return null
  return (
    <p className="flex items-center gap-1.5 text-xs text-warning">
      <TriangleAlert className="size-3.5" /> {item.stale}
    </p>
  )
}
