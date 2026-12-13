import { Cable, MessageSquare, X } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

import { ArtefactFiles } from '@/components/artefact/ArtefactFiles'
import { CodeEditor } from '@/components/artefact/Editors'
import { Proposals } from '@/components/artefact/Proposals'
import { Diagram } from '@/components/design/Diagram'
import { DesignQuestions } from '@/components/output/DesignQuestions'
import { Problems } from '@/components/output/Problems'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useAction, useDesign, useJob } from '@/lib/queries'
import { useSelection } from '@/lib/selection'
import type { ApiContract, DesignKind } from '@/lib/types'

/**
 * P2: the diagrams, drawn from design.json every time (never edited as PlantUML), so they
 * always match the model and each other (P3). Pick an element to ask about it in the chat.
 */
export function DesignView({ name }: { name: string }) {
  const { highlight, setHighlight } = useSelection()
  const design = useDesign(name, highlight)
  const view = design.data?.view
  if (design.error) return <p className="text-destructive">{design.error.message}</p>
  if (!design.data) return null
  if (!view) return <DesignQuestions name={name} />
  const kinds = view.kinds
  const first = highlight
    ? (kinds.find((k) => k.elements.some((e) => e.id === highlight))?.kind ?? 'use_case')
    : 'use_case'
  return (
    <div className="space-y-4">
      {view.language_note && (
        <p className="rounded-2xl bg-card p-4 text-sm text-warning">{view.language_note}</p>
      )}
      <Proposals name={name} artefact="design" />
      <Problems
        problems={view.problems}
        none="Design check: no problems found"
        title="Design check"
        hint="Problems block the approval of the design; warnings don't."
      />
      {view.highlight && (
        <div className="flex items-center gap-3 rounded-2xl bg-card px-4 py-3 text-sm">
          <span>
            Highlighted from the trace: <code className="font-mono">{view.highlight}</code> (drawn in yellow)
          </span>
          <Button
            size="icon-xs"
            variant="ghost"
            aria-label="Clear the highlight"
            onClick={() => setHighlight(null)}
          >
            <X />
          </Button>
        </div>
      )}
      {view.renderer_note && <p className="text-sm text-warning">{view.renderer_note}</p>}
      <Tabs key={first} defaultValue={first}>
        <TabsList className="flex-wrap">
          {kinds.map((kind) => (
            <TabsTrigger key={kind.kind} value={kind.kind}>
              {kind.label}
            </TabsTrigger>
          ))}
          {view.api.offers_http && <TabsTrigger value="api">API</TabsTrigger>}
          <TabsTrigger value="decisions">Decisions</TabsTrigger>
          <TabsTrigger value="model">Model</TabsTrigger>
          <TabsTrigger value="files">Files</TabsTrigger>
        </TabsList>
        {kinds.map((kind) => (
          <TabsContent key={kind.kind} value={kind.kind}>
            <DiagramKind kind={kind} />
          </TabsContent>
        ))}
        {view.api.offers_http && (
          <TabsContent value="api">
            <ApiContractView name={name} api={view.api} />
          </TabsContent>
        )}
        <TabsContent value="decisions">
          <div className="space-y-3 rounded-2xl bg-card p-5">
            <ElementPicker elements={view.decisions} />
            {view.decisions_markdown ? (
              <article className="prose-doc text-sm leading-relaxed">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{view.decisions_markdown}</ReactMarkdown>
              </article>
            ) : (
              <p className="text-sm text-muted-foreground">No design decisions recorded yet.</p>
            )}
          </div>
        </TabsContent>
        <TabsContent value="model">
          <div className="space-y-2 rounded-2xl bg-card p-4">
            <p className="text-xs text-muted-foreground">
              The model all diagrams are drawn from. Change it under Files (design/design.json) or by asking
              in the chat; the diagrams follow.
            </p>
            <CodeEditor path="design.json" value={JSON.stringify(view.model, null, 2)} height={520} />
          </div>
        </TabsContent>
        <TabsContent value="files">
          <ArtefactFiles name={name} artefact="design" />
        </TabsContent>
      </Tabs>
    </div>
  )
}

/** Step 37: the endpoints of the components that offer HTTP, written by the Architect. */
function ApiContractView({ name, api }: { name: string; api: ApiContract }) {
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  return (
    <div className="space-y-3 rounded-2xl bg-card p-5 text-sm">
      <div className="flex flex-wrap items-center gap-3">
        <Button
          size="sm"
          variant="secondary"
          disabled={running || action.isPending}
          onClick={() => action.mutate({ path: '/design/api-contract' })}
        >
          <Cable /> {api.endpoints.length ? 'Write the API contract again' : 'Write the API contract'}
        </Button>
        <span className="text-xs text-muted-foreground">
          The Architect proposes the endpoints; you review them under Proposed changes.{' '}
          {api.openapi && (
            <>
              <code className="font-mono">{api.openapi}</code> is generated from them (see Files).
            </>
          )}
        </span>
      </div>
      {api.note && <p className="text-warning">{api.note}</p>}
      {api.endpoints.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead className="text-xs text-muted-foreground">
              <tr>
                <th className="py-1 pr-3">Endpoint</th>
                <th className="py-1 pr-3">Fields</th>
                <th className="py-1 pr-3">Answers</th>
                <th className="py-1 pr-3">Errors</th>
                <th className="py-1 pr-3">Use cases</th>
                <th className="py-1">Handler</th>
              </tr>
            </thead>
            <tbody>
              {api.endpoints.map((e) => (
                <tr key={e.id} className="border-t border-border align-top text-xs">
                  <td className="min-w-48 py-1.5 pr-3">
                    <code className="font-mono whitespace-nowrap">
                      {e.id} {e.method} {e.path}
                    </code>
                    <div className="text-muted-foreground">{e.summary}</div>
                  </td>
                  <td className="py-1.5 pr-3">
                    {e.request.map((p) => `${p.name}: ${p.type ?? '?'}`).join(', ') || '–'}
                  </td>
                  <td className="py-1.5 pr-3">{e.response}</td>
                  <td className="min-w-40 py-1.5 pr-3">
                    {e.errors.length ? e.errors.map((error) => <div key={error}>{error}</div>) : '–'}
                  </td>
                  <td className="py-1.5 pr-3 font-mono">
                    {e.use_case_ids.map((id) => (
                      <span key={id} className="mr-1 inline-block whitespace-nowrap">
                        {id}
                      </span>
                    ))}
                  </td>
                  <td className="py-1.5 font-mono">{e.handler.replace('.', '.\u200b')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function DiagramKind({ kind }: { kind: DesignKind }) {
  if (!kind.diagrams.length)
    return <p className="rounded-2xl bg-card p-5 text-sm text-muted-foreground">{kind.empty}</p>
  const several = kind.diagrams.length > 1
  return (
    <div className="space-y-4 rounded-2xl bg-card p-5">
      <ElementPicker elements={kind.elements} />
      {kind.diagrams.map((diagram) => (
        <div key={diagram.key} className="space-y-2">
          {several && <h3 className="text-sm font-medium">{diagram.title}</h3>}
          {diagram.problems.map((problem) => (
            <p
              key={problem.message}
              className={problem.blocking ? 'text-sm text-destructive' : 'text-sm text-warning'}
            >
              {problem.message}
            </p>
          ))}
          <Diagram diagram={diagram} />
        </div>
      ))}
    </div>
  )
}

/** Choose an element to talk about: the chat then has it as context (step 9). */
export function ElementPicker({ elements }: { elements: { id: string; label: string }[] }) {
  const { element, setElement } = useSelection()
  if (!elements.length) return null
  return (
    <label className="flex items-center gap-2 text-sm">
      <MessageSquare className="size-4 text-muted-foreground" />
      <select
        aria-label="Ask about an element"
        value={elements.some((e) => e.id === element) ? (element ?? '') : ''}
        onChange={(e) => setElement(e.target.value || null)}
        className="h-9 max-w-full rounded-full border bg-background px-3 text-sm"
      >
        <option value="">Choose an element, then ask in the chat: “Why …?” or “Show an alternative …”</option>
        {elements.map((item) => (
          <option key={item.id} value={item.id}>
            {item.label.trim()}
          </option>
        ))}
      </select>
    </label>
  )
}
