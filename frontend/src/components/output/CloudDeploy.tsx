import { useQuery } from '@tanstack/react-query'
import { CloudUpload, ExternalLink, FlaskConical, Trash2 } from 'lucide-react'
import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { api, projectPath } from '@/lib/api'
import { keys, useAction, useJob } from '@/lib/queries'

interface Deployed {
  status: 'deploying' | 'deployed' | 'failed' | 'waiting' | 'removing' | 'removed'
  time: string
  url?: string
  repo?: string
  images?: string
  run?: string
  urls?: Record<string, string>
  missing?: string[]
  log?: string
  system_tests?: { passed: number; failed: number; errors: number; against: string }
}

interface TargetState {
  ok: boolean
  account: string | null
  message: string | null
  prepared: boolean
  cost: string
  deployed: Deployed | null
}

interface DeployState {
  targets: { github: TargetState; azure: TargetState }
  repo: string
  env: string
  location: string
  azure_folder: string
  secrets: string[]
}

const TITLES = { github: 'GitHub: repository and images', azure: 'Azure Container Apps' } as const

/**
 * Step 45: deploying from here, with your own accounts. You sign in in your own terminal
 * (`gh auth login`, `azd auth login`); the environment never asks for or stores credentials.
 * Every deployment and removal is a click you confirm, with what it costs.
 */
export function CloudDeploy({ name }: { name: string }) {
  const state = useQuery({
    queryKey: keys.part(name, 'cloud-deploy'),
    queryFn: () => api.get<DeployState>(projectPath(name, '/cloud/deploy')),
  })
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const [confirmed, setConfirmed] = useState<Record<string, boolean>>({})
  const [isPublic, setPublic] = useState(true)
  const [location, setLocation] = useState<string | null>(null)
  const [subscription, setSubscription] = useState('')
  const [environment, setEnvironment] = useState('')
  const data = state.data
  if (!data) return null

  return (
    <section aria-label="Deploy to the cloud" className="space-y-4 rounded-2xl bg-card p-5">
      <header>
        <h2 className="flex items-center gap-2 font-medium">
          <CloudUpload className="size-4" /> Deploy to the cloud
        </h2>
        <p className="text-xs text-muted-foreground">
          With your own accounts: sign in in your own terminal; the environment never asks for or stores your
          credentials. First GitHub (it builds the images), then Azure (it runs them).
        </p>
      </header>
      {(['github', 'azure'] as const).map((id) => {
        const target = data.targets[id]
        const deployed = target.deployed
        const live = deployed && !['removed', 'failed'].includes(deployed.status)
        const ready = target.ok && target.prepared && !!confirmed[id] && !running
        return (
          <div key={id} className="space-y-2 rounded-xl bg-background p-3 text-sm" aria-label={TITLES[id]}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium">{TITLES[id]}</span>
              <span className="text-xs text-muted-foreground">
                {target.ok ? `signed in${target.account ? ` as ${target.account}` : ''}` : 'not signed in'}
                {deployed && `, ${deployed.status}`}
              </span>
            </div>
            {target.message && <p className="text-xs text-warning">{target.message}</p>}
            {!target.prepared && (
              <p className="text-xs text-muted-foreground">
                Prepare {id === 'github' ? 'Container images' : 'Azure Container Apps'} above first.
              </p>
            )}
            <p className="text-xs text-muted-foreground">{target.cost}</p>
            {id === 'github' && (
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={isPublic} onChange={() => setPublic(!isPublic)} />
                Public repository ({data.repo}): free, and Azure can pull its images
              </label>
            )}
            {id === 'azure' && (
              <div className="flex flex-wrap gap-2 text-xs">
                <label className="flex items-center gap-1">
                  Region
                  <input
                    className="w-40 rounded-md border bg-card px-2 py-1"
                    value={location ?? data.location}
                    onChange={(e) => setLocation(e.target.value)}
                  />
                </label>
                <label className="flex items-center gap-1">
                  Subscription ID (optional)
                  <input
                    className="w-72 rounded-md border bg-card px-2 py-1 font-mono"
                    value={subscription}
                    placeholder="azd's default"
                    onChange={(e) => setSubscription(e.target.value)}
                  />
                </label>
                <label className="flex w-full flex-col gap-1">
                  Existing environment (optional): for a subscription that allows only one Container Apps
                  environment. Its resource ID; choose its region above. The app gets a resource group of its
                  own; nothing else is added to the environment, and volumes are temporary there.
                  <input
                    className="rounded-md border bg-card px-2 py-1 font-mono"
                    value={environment}
                    placeholder="/subscriptions/…/resourceGroups/…/providers/Microsoft.App/managedEnvironments/…"
                    onChange={(e) => setEnvironment(e.target.value)}
                  />
                </label>
              </div>
            )}
            {id === 'azure' && data.secrets.length > 0 && (
              <div className="text-xs text-muted-foreground">
                Set the app&apos;s secrets yourself, in your terminal in{' '}
                <code className="break-all">{data.azure_folder}</code>:
                <pre className="mt-1 overflow-auto rounded-md bg-card p-2 font-mono">
                  {data.secrets.map((key) => `azd env set ${key} <value> -e ${data.env}`).join('\n')}
                </pre>
              </div>
            )}
            <label className="flex items-start gap-2 text-xs">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={!!confirmed[id]}
                onChange={() => setConfirmed({ ...confirmed, [id]: !confirmed[id] })}
              />
              I know what it costs and how to remove it.
            </label>
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                disabled={!ready}
                onClick={() =>
                  action.mutate({
                    path: '/cloud/deploy',
                    body: {
                      target: id,
                      confirm: true,
                      public: isPublic,
                      location: location ?? data.location,
                      subscription: subscription.trim() || null,
                      environment: environment.trim() || null,
                    },
                  })
                }
              >
                <CloudUpload /> Deploy
              </Button>
              {live && (
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={running || !confirmed[id]}
                  onClick={() =>
                    action.mutate({ path: '/cloud/remove', body: { target: id, confirm: true } })
                  }
                >
                  <Trash2 /> Remove
                </Button>
              )}
              {id === 'azure' && deployed?.status === 'deployed' && (
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={running}
                  onClick={() => action.mutate({ path: '/cloud/system-tests' })}
                >
                  <FlaskConical /> Run the system tests against it
                </Button>
              )}
            </div>
            {deployed?.status === 'deployed' && (
              <ul className="space-y-1 text-xs">
                {deployed.url && (
                  <li>
                    <a
                      className="inline-flex items-center gap-1 underline"
                      href={deployed.url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {deployed.repo} <ExternalLink className="size-3" />
                    </a>
                    {deployed.images && (
                      <span className="ml-2 font-mono">{deployed.images}/&lt;service&gt;</span>
                    )}
                  </li>
                )}
                {Object.entries(deployed.urls ?? {}).map(([service, url]) => (
                  <li key={service}>
                    {service}:{' '}
                    <a
                      className="inline-flex items-center gap-1 underline"
                      href={url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {url} <ExternalLink className="size-3" />
                    </a>
                  </li>
                ))}
              </ul>
            )}
            {deployed?.system_tests && (
              <p
                className={
                  deployed.system_tests.failed || deployed.system_tests.errors
                    ? 'text-destructive'
                    : 'text-success'
                }
              >
                System tests against {deployed.system_tests.against}: {deployed.system_tests.passed} passed,{' '}
                {deployed.system_tests.failed} failed
              </p>
            )}
            {deployed?.log && (
              <details>
                <summary className="cursor-pointer text-xs text-muted-foreground">What ran</summary>
                <pre className="mt-2 max-h-64 overflow-auto rounded-xl bg-card p-3 font-mono text-xs">
                  {deployed.log}
                </pre>
              </details>
            )}
          </div>
        )
      })}
    </section>
  )
}
