import { useQuery } from '@tanstack/react-query'
import { Circle, ExternalLink, Pause, Play, RotateCw, Square, SquareTerminal, WifiOff } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { AgentOrb } from '@/components/AgentOrb'
import { Terminal } from '@/components/run/Terminal'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api, projectPath } from '@/lib/api'
import { keys, useAction } from '@/lib/queries'
import { cn } from '@/lib/utils'

interface Endpoint {
  service: string
  port: number
  local_port: number
  path: string
  url: string
}

interface RunState {
  can_run: boolean
  status: 'stopped' | 'starting' | 'running' | 'failed' | 'stopping'
  targets: { service: string; port: number; path: string }[]
  terminals: string[]
  silent?: string[]
  listen_seconds?: number
  settings: { key: string; example: string }[]
  idle_minutes: number
  endpoints?: Endpoint[]
  services?: Record<string, { state: string; crash: string | null; network: boolean }>
  error?: string | null
  log?: string
  outdated?: boolean
  recording?: { session: string; steps: number; problems: number; paused: boolean } | null
}

/**
 * P6, step 26: run the deployed software inside the environment and use it. It runs in
 * Docker on its own network like the smoke test (no internet); the pages open through a
 * way in on 127.0.0.1, each service's log is live, command line programs get a terminal.
 * The Atelier itself is always at 127.0.0.1 too (lib/address.ts), so the software's own
 * cookies count as same-site in the panel's iframe and a login there holds.
 */
export function RunPanel({ name }: { name: string }) {
  const state = useQuery({
    queryKey: keys.part(name, 'run'),
    queryFn: () => api.get<RunState>(projectPath(name, '/run')),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'starting' || status === 'stopping' ? 1500 : status === 'running' ? 5000 : false
    },
  })
  const action = useAction(name)
  const [settings, setSettings] = useState<Record<string, string>>({})
  const data = state.data
  if (!data || !data.can_run) return null
  const running = data.status === 'running'
  const filled = Object.fromEntries(Object.entries(settings).filter(([, value]) => value.trim() !== ''))
  const start = () => action.mutate({ path: '/run/start', body: { settings: filled } })

  return (
    <section aria-label="Run it" className="space-y-4 rounded-2xl bg-card p-5">
      <header className="flex flex-wrap items-center gap-3">
        <div className="min-w-0">
          <h2 className="font-medium">Run it here</h2>
          <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <WifiOff className="size-3.5" /> In Docker on its own network, like the smoke test: no internet,
            so calls to outside services fail. Stops after {data.idle_minutes} minutes without use.
          </p>
        </div>
        <div className="ml-auto flex gap-2">
          {data.status === 'stopped' || data.status === 'failed' ? (
            <Button onClick={start} disabled={action.isPending}>
              <Play /> Run
            </Button>
          ) : (
            <>
              {data.outdated && (
                <Button
                  variant="brand"
                  disabled={action.isPending}
                  onClick={() => action.mutate({ path: '/run/stop' }, { onSuccess: () => start() })}
                >
                  <RotateCw /> Restart
                </Button>
              )}
              <Button
                variant="secondary"
                disabled={data.status === 'stopping'}
                onClick={() => action.mutate({ path: '/run/stop' })}
              >
                <Square /> Stop
              </Button>
            </>
          )}
        </div>
      </header>

      {data.status === 'starting' && (
        <p className="flex items-center gap-3 text-sm" role="status">
          <AgentOrb state="connecting" size={20} /> Building and starting it in Docker … (the first time can
          take a few minutes)
        </p>
      )}
      {data.outdated && (
        <p className="text-sm text-warning">
          The code or the deployment changed since it started: restart to see the change.
        </p>
      )}
      {data.status === 'failed' && (
        <div className="space-y-2 text-sm">
          <p className="text-destructive">{data.error}</p>
          {data.log && (
            <pre className="max-h-64 overflow-auto rounded-xl bg-background p-3 font-mono text-xs">
              {data.log}
            </pre>
          )}
        </div>
      )}

      {(data.status === 'stopped' || data.status === 'failed') && data.settings.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer text-muted-foreground">
            Settings for this run (from config.example)
          </summary>
          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            {data.settings.map(({ key, example }) => (
              <label key={key} className="space-y-1">
                <span className="font-mono text-xs">{key}</span>
                <Input
                  value={settings[key] ?? ''}
                  placeholder={example}
                  onChange={(e) => setSettings((s) => ({ ...s, [key]: e.target.value }))}
                  className="h-8 bg-background font-mono text-xs"
                />
              </label>
            ))}
          </div>
          <p className="mt-2 text-xs text-muted-foreground">
            Empty fields keep the example value. Used for this run only, never the environment’s own .env.
          </p>
        </details>
      )}

      {running && data.silent && data.silent.length > 0 && (
        <p className="text-sm text-warning">
          {data.silent.join(', ')} did not accept connections within {data.listen_seconds ?? 30} seconds of
          starting. Its log below may say why; if it only needed longer, load the page again.
        </p>
      )}
      {running && data.recording && <RecordingBadge name={name} recording={data.recording} />}
      {running && <Running name={name} data={data} />}
    </section>
  )
}

/** Step 27: what you do in the running software is recorded, until you pause it (R13). */
function RecordingBadge({
  name,
  recording,
}: {
  name: string
  recording: NonNullable<RunState['recording']>
}) {
  const action = useAction(name)
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm" aria-label="Recording">
      <span className={cn('chip-glass flex items-center gap-1.5', !recording.paused && 'text-destructive')}>
        <Circle className={cn('size-2.5', !recording.paused && 'animate-pulse fill-current')} />
        {recording.paused ? 'Recording paused' : 'Recording'}: {recording.session}, {recording.steps} steps
        {recording.problems > 0 && `, ${recording.problems} problem(s)`}
      </span>
      <Button
        size="xs"
        variant="secondary"
        disabled={action.isPending}
        onClick={() => action.mutate({ path: '/run/recording', body: { paused: !recording.paused } })}
      >
        {recording.paused ? <Circle /> : <Pause />} {recording.paused ? 'Resume' : 'Pause'}
      </Button>
      <span className="text-xs text-muted-foreground">
        Clicks, inputs and requests, secrets masked; they stay on this computer.
      </span>
    </div>
  )
}

function Running({ name, data }: { name: string; data: RunState }) {
  const endpoints = data.endpoints ?? []
  const [shown, setShown] = useState(endpoints[0]?.url ?? null)
  const services = Object.entries(data.services ?? {})
  const [logOf, setLogOf] = useState<string | null>(services[0]?.[0] ?? null)
  return (
    <div className="space-y-4">
      {services.length > 0 && (
        <ul className="flex flex-wrap gap-2" aria-label="Services">
          {services.map(([service, info]) => (
            <li key={service}>
              <button
                type="button"
                onClick={() => setLogOf(service)}
                aria-pressed={logOf === service}
                title={info.crash ?? undefined}
                className={cn(
                  'chip-glass cursor-pointer',
                  info.state !== 'running'
                    ? 'text-destructive'
                    : info.crash
                      ? 'text-warning'
                      : 'text-success',
                  logOf === service && 'ring-1 ring-brand',
                )}
              >
                {service}: {info.state}
                {info.crash ? ', logged an error' : ''}
              </button>
            </li>
          ))}
        </ul>
      )}
      {endpoints.length > 0 && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            {endpoints.map((endpoint) => (
              <span key={endpoint.url} className="flex items-center gap-1">
                <Button
                  size="xs"
                  variant={shown === endpoint.url ? 'default' : 'secondary'}
                  onClick={() => setShown(endpoint.url)}
                >
                  {endpoint.service}:{endpoint.port}
                </Button>
                <Button
                  asChild
                  size="icon-xs"
                  variant="ghost"
                  aria-label={`Open ${endpoint.service} in a new tab`}
                >
                  <a href={endpoint.url} target="_blank" rel="noreferrer">
                    <ExternalLink />
                  </a>
                </Button>
              </span>
            ))}
            {shown && <code className="font-mono text-xs text-muted-foreground">{shown}</code>}
          </div>
          {shown && (
            <iframe
              key={shown}
              title="The running software"
              src={shown}
              className="h-[560px] w-full rounded-xl border bg-white"
              sandbox="allow-scripts allow-forms allow-same-origin allow-popups allow-modals allow-downloads"
            />
          )}
        </div>
      )}
      {logOf && <Logs name={name} service={logOf} />}
      {data.terminals.map((service) => (
        <TerminalLauncher key={service} name={name} service={service} />
      ))}
    </div>
  )
}

/** A service's log, live. */
function Logs({ name, service }: { name: string; service: string }) {
  const [lines, setLines] = useState<string[]>([])
  const bottom = useRef<HTMLDivElement>(null)
  useEffect(() => {
    setLines([])
    const source = new EventSource(
      `/api${projectPath(name, `/run/logs?service_name=${encodeURIComponent(service)}`)}`,
    )
    source.addEventListener('line', (event) => {
      const line = JSON.parse((event as MessageEvent).data) as string
      setLines((current) => [...current.slice(-999), line])
    })
    source.addEventListener('end', () => source.close())
    return () => source.close()
  }, [name, service])
  useEffect(() => {
    // Braces: Chrome's scrollIntoView now returns a promise, which an effect must not return.
    void bottom.current?.scrollIntoView({ block: 'nearest' })
  }, [lines.length])
  return (
    <details open className="rounded-xl bg-background p-3">
      <summary className="cursor-pointer text-xs text-muted-foreground">Log of {service} (live)</summary>
      <pre
        aria-label={`Log of ${service}`}
        className="mt-2 max-h-72 overflow-auto font-mono text-xs whitespace-pre-wrap"
      >
        {lines.join('\n') || '…'}
        <div ref={bottom} />
      </pre>
    </details>
  )
}

function TerminalLauncher({ name, service }: { name: string; service: string }) {
  const [args, setArgs] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  return (
    <div className="space-y-2 rounded-xl bg-background p-3">
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          setOpen(open === null ? args : null)
        }}
      >
        <SquareTerminal className="size-4 text-muted-foreground" />
        <span className="text-sm">{service}</span>
        <Input
          aria-label={`Arguments for ${service}`}
          placeholder="arguments, e.g. --help"
          value={args}
          onChange={(e) => setArgs(e.target.value)}
          disabled={open !== null}
          className="h-8 max-w-72 bg-card font-mono text-xs"
        />
        <Button size="sm" type="submit" variant={open === null ? 'default' : 'secondary'}>
          {open === null ? 'Run in a terminal' : 'Close the terminal'}
        </Button>
      </form>
      {open !== null && <Terminal name={name} service={service} args={open} />}
    </div>
  )
}
