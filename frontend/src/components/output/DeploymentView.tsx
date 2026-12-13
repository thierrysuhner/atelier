import { useQuery } from '@tanstack/react-query'
import { CircleCheck, CircleX, Play, Sparkles, Wrench } from 'lucide-react'

import { ArtefactFiles } from '@/components/artefact/ArtefactFiles'
import { Proposals } from '@/components/artefact/Proposals'
import { CloudDeploy } from '@/components/output/CloudDeploy'
import { CloudPanel } from '@/components/output/CloudPanel'
import { SystemTests } from '@/components/output/SystemTests'
import { Explorer } from '@/components/run/Explorer'
import { RunPanel } from '@/components/run/RunPanel'
import { Sessions } from '@/components/run/Sessions'
import { Button } from '@/components/ui/button'
import { api, projectPath } from '@/lib/api'
import { keys, useAction, useJob } from '@/lib/queries'

interface DeploymentState {
  has_deployment: boolean
  can_write: boolean
  blocked: string | null
  problems?: string[]
  smoke?: {
    current: boolean
    ok: boolean
    message: string
    steps: {
      step: string
      ok: boolean
      detail: string
      /** Step 37: each endpoint of the API contract and its answer; a page's forms. */
      endpoints?: { id: string; route: string; ok: boolean; detail: string; forms?: unknown[] }[]
    }[]
    log: string
  } | null
  can_fix?: boolean
  fix_refusal?: string | null
  run_it?: string | null
}

/** P6: the deployment, its check against the design, and the smoke test (step 15). */
export function DeploymentView({ name }: { name: string }) {
  const state = useQuery({
    queryKey: keys.part(name, 'deployment'),
    queryFn: () => api.get<DeploymentState | null>(projectPath(name, '/deployment')),
  })
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const data = state.data
  if (data === null)
    return <p className="rounded-2xl bg-card p-6 text-sm text-muted-foreground">There is no design yet.</p>
  if (!data) return null
  if (!data.has_deployment) {
    return (
      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-4 rounded-2xl bg-card p-6">
          <p className="text-sm text-muted-foreground">
            {data.blocked ?? 'The DevOps agent writes the deployment from the approved design.'}
          </p>
          {data.can_write && (
            <Button disabled={running} onClick={() => action.mutate({ path: '/deployment/write' })}>
              <Sparkles /> Write the deployment
            </Button>
          )}
        </div>
        <ArtefactFiles name={name} artefact="deployment" />
      </div>
    )
  }
  const smoke = data.smoke
  return (
    <div className="space-y-4">
      <Proposals name={name} artefact="deployment" />
      {data.problems && data.problems.length > 0 ? (
        <div className="rounded-2xl bg-card p-5 text-sm">
          <p className="text-warning">
            Deployment check: {data.problems.length} difference(s) from the design.
          </p>
          <ul className="mt-2 list-disc pl-5">
            {data.problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="chip-glass text-success">Deployment check: it matches the design</p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button disabled={running} onClick={() => action.mutate({ path: '/deployment/smoke' })}>
          <Play /> Run smoke test
        </Button>
        {data.can_fix && data.fix_refusal && (
          <span className="self-center text-xs text-muted-foreground">{data.fix_refusal}</span>
        )}
        {data.can_fix && !data.fix_refusal && (
          <Button
            variant="secondary"
            disabled={running}
            onClick={() => action.mutate({ path: '/deployment/fix' })}
          >
            <Wrench /> Fix it
          </Button>
        )}
      </div>
      <section aria-label="Smoke test" className="space-y-3 rounded-2xl bg-card p-5">
        {!smoke && <p className="text-sm text-muted-foreground">The smoke test hasn’t run yet.</p>}
        {smoke && (
          <>
            {!smoke.current && (
              <p className="text-sm text-warning">
                The code or the deployment changed since this smoke test. Run it again.
              </p>
            )}
            <p
              className={
                smoke.ok ? 'text-sm font-medium text-success' : 'text-sm font-medium text-destructive'
              }
            >
              Smoke test: {smoke.message}
            </p>
            <ul className="space-y-1 text-sm">
              {smoke.steps.map((step, index) => (
                <li key={index} className="flex items-start gap-2">
                  {step.ok ? (
                    <CircleCheck className="mt-0.5 size-4 shrink-0 text-success" />
                  ) : (
                    <CircleX className="mt-0.5 size-4 shrink-0 text-destructive" />
                  )}
                  <span>
                    <code className="font-mono text-xs">{step.step}</code>
                    {step.detail && <span className="text-muted-foreground"> ({step.detail})</span>}
                    {step.endpoints && (
                      <details className="mt-1">
                        <summary className="cursor-pointer text-xs text-muted-foreground">
                          {step.endpoints.length} endpoint(s)
                        </summary>
                        <ul className="mt-1 space-y-0.5 text-xs">
                          {step.endpoints.map((e) => (
                            <li key={e.id} className={e.ok ? '' : 'text-destructive'}>
                              <code className="font-mono">
                                {e.id} {e.route}
                              </code>
                              : {e.detail}
                              {e.forms?.length ? `, ${e.forms.length} form(s)` : ''}
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}
                  </span>
                </li>
              ))}
            </ul>
            {smoke.log && (
              <details>
                <summary className="cursor-pointer text-sm text-muted-foreground">Logs</summary>
                <pre className="mt-2 max-h-80 overflow-auto rounded-xl bg-background p-3 font-mono text-xs">
                  {smoke.log}
                </pre>
              </details>
            )}
          </>
        )}
      </section>
      <SystemTests name={name} />
      <RunPanel name={name} />
      <Explorer name={name} />
      <Sessions name={name} />
      <CloudPanel name={name} />
      <CloudDeploy name={name} />
      {data.run_it && (
        <div className="space-y-2 rounded-2xl bg-card p-5">
          <p className="text-sm font-medium">
            Run it yourself (from the project folder, with Docker running)
          </p>
          <pre className="overflow-auto rounded-xl bg-background p-3 font-mono text-xs">{data.run_it}</pre>
          <p className="text-xs text-muted-foreground">
            Stop it with ./run.sh stop. Settings are in .env, made from config.example.
          </p>
        </div>
      )}
      <ArtefactFiles name={name} artefact="deployment" />
    </div>
  )
}
