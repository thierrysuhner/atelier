import { useQuery } from '@tanstack/react-query'
import { Cloud, ShieldCheck } from 'lucide-react'
import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { api, projectPath } from '@/lib/api'
import { keys, useAction, useJob } from '@/lib/queries'
import { cn } from '@/lib/utils'

interface Target {
  id: string
  title: string
  fits: boolean
  reason: string | null
  prepared: boolean
  files: string[]
}

interface CloudState {
  targets: Target[]
  problems: string[]
  lint: { tools: Record<string, { ok: boolean; log: string }>; time: string; current: boolean } | null
  settings: { key: string; secret: boolean }[]
}

/**
 * Step 30: the deployment, prepared for the cloud (not deployed: that needs your account and
 * costs money). Files for Azure Container Apps, Render, an image workflow, or GitHub Pages,
 * generated from the checked compose file, with a DEPLOY.md each.
 */
export function CloudPanel({ name }: { name: string }) {
  const state = useQuery({
    queryKey: keys.part(name, 'cloud'),
    queryFn: () => api.get<CloudState | null>(projectPath(name, '/cloud')),
  })
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const [chosen, setChosen] = useState<string[]>([])
  const data = state.data
  if (!data) return null
  const prepared = data.targets.filter((t) => t.prepared)
  const toggle = (id: string) =>
    setChosen((current) => (current.includes(id) ? current.filter((x) => x !== id) : [...current, id]))

  return (
    <section aria-label="Prepare for the cloud" className="space-y-4 rounded-2xl bg-card p-5">
      <header>
        <h2 className="flex items-center gap-2 font-medium">
          <Cloud className="size-4" /> Prepare for the cloud
        </h2>
        <p className="text-xs text-muted-foreground">
          The files and the steps to deploy it yourself. Nothing is deployed from here: that needs your
          account, and it costs money. Settings become parameters; secrets never get a value.
        </p>
      </header>
      <ul className="space-y-2">
        {data.targets.map((target) => (
          <li key={target.id}>
            <label
              className={cn(
                'flex items-start gap-3 rounded-xl bg-background p-3 text-sm',
                !target.fits && 'opacity-60',
              )}
            >
              <input
                type="checkbox"
                className="mt-1"
                aria-label={target.title}
                disabled={!target.fits}
                checked={chosen.includes(target.id)}
                onChange={() => toggle(target.id)}
              />
              <span className="min-w-0 flex-1">
                <span className="font-medium">{target.title}</span>
                {target.prepared && <span className="ml-2 text-xs text-success">prepared</span>}
                {target.reason && (
                  <span className="block text-xs text-muted-foreground">{target.reason}</span>
                )}
                {target.fits && (
                  <span className="block font-mono text-[11px] break-all text-muted-foreground">
                    {target.files.join(', ')}
                  </span>
                )}
              </span>
            </label>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          disabled={running || !chosen.length}
          onClick={() =>
            action.mutate(
              { path: '/cloud/prepare', body: { targets: chosen } },
              { onSuccess: () => setChosen([]) },
            )
          }
        >
          <Cloud /> Prepare {chosen.length ? `(${chosen.length})` : ''}
        </Button>
        <Button
          size="sm"
          variant="secondary"
          disabled={running || !prepared.length}
          onClick={() => action.mutate({ path: '/cloud/lint' })}
        >
          <ShieldCheck /> Check offline (Bicep, actionlint)
        </Button>
      </div>
      {data.settings.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Settings it needs (from config.example):{' '}
          {data.settings.map((s) => `${s.key}${s.secret ? ' (secret)' : ''}`).join(', ')}
        </p>
      )}
      {prepared.length > 0 && data.problems.length === 0 && (
        <p className="text-sm text-success">The cloud files match the compose file.</p>
      )}
      {data.problems.length > 0 && (
        <ul className="space-y-1 text-sm text-destructive">
          {data.problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
      {data.lint && (
        <div className="space-y-2 text-sm">
          {!data.lint.current && (
            <p className="text-warning">The cloud files changed since this check. Check again.</p>
          )}
          {Object.entries(data.lint.tools).map(([tool, found]) => (
            <details key={tool}>
              <summary className={cn('cursor-pointer', found.ok ? 'text-success' : 'text-destructive')}>
                {tool}: {found.ok ? 'passes' : 'found problems'}
              </summary>
              {found.log && (
                <pre className="mt-2 max-h-64 overflow-auto rounded-xl bg-background p-3 font-mono text-xs">
                  {found.log}
                </pre>
              )}
            </details>
          ))}
        </div>
      )}
    </section>
  )
}
