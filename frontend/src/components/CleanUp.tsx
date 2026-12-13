import { useQuery } from '@tanstack/react-query'
import { Sprout, X } from 'lucide-react'
import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { api, projectPath } from '@/lib/api'
import { keys, useAction, useJob } from '@/lib/queries'

interface Item {
  id: string
  kind: string
  what: string
  why: string
  size: number | null
  place: 'project' | 'docker'
}

interface Plan {
  items: Item[]
  bytes: number
  notes: string[]
  keeps: string
}

const PLACES = {
  project: 'In this project',
  docker:
    'Docker on this computer: shared by all projects, rebuilt when needed again; images share layers, so less space may be freed',
} as const

function readable(size: number): string {
  for (const [unit, factor] of [
    ['GB', 1e9],
    ['MB', 1e6],
    ['kB', 1e3],
  ] as const) {
    if (size >= factor) return `${(size / factor).toFixed(1)} ${unit}`
  }
  return `${size} B`
}

/**
 * Step 46: the Gardener. Shows what it would remove and how much space (nothing changes until
 * you confirm), then removes what you ticked and the list still shows.
 */
export function CleanUp({ name, onClose }: { name: string; onClose: () => void }) {
  const plan = useQuery({
    queryKey: keys.part(name, 'cleanup'),
    queryFn: () => api.get<Plan>(projectPath(name, '/cleanup')),
  })
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const [unticked, setUnticked] = useState<Set<string>>(new Set())
  const items = plan.data?.items ?? []
  const chosen = items.filter((item) => !unticked.has(item.id))
  const size = chosen.reduce((sum, item) => sum + (item.size ?? 0), 0)

  const toggle = (ids: string[], on: boolean) => {
    const next = new Set(unticked)
    for (const id of ids) {
      if (on) next.delete(id)
      else next.add(id)
    }
    setUnticked(next)
  }

  return (
    <section aria-label="Clean up" className="space-y-3 rounded-2xl bg-card p-5 text-sm">
      <header className="flex items-start justify-between gap-2">
        <div>
          <h2 className="flex items-center gap-2 font-medium">
            <Sprout className="size-4" /> Clean up
          </h2>
          <p className="text-xs text-muted-foreground">{plan.data?.keeps}</p>
        </div>
        <Button size="icon" variant="ghost" aria-label="Close" onClick={onClose}>
          <X />
        </Button>
      </header>
      {plan.isLoading && <p className="text-muted-foreground">Looking for what is no longer needed …</p>}
      {plan.data?.notes.map((note) => (
        <p key={note} className="text-xs text-warning">
          {note}
        </p>
      ))}
      {plan.data && items.length === 0 && <p className="text-muted-foreground">Nothing to clean up.</p>}
      {(['project', 'docker'] as const).map((place) => {
        const group = items.filter((item) => item.place === place)
        if (group.length === 0) return null
        const all = group.every((item) => !unticked.has(item.id))
        return (
          <div key={place} className="space-y-1">
            <label className="flex items-center gap-2 text-xs font-medium">
              <input
                type="checkbox"
                checked={all}
                onChange={() =>
                  toggle(
                    group.map((item) => item.id),
                    !all,
                  )
                }
              />
              {PLACES[place]} ({group.length})
            </label>
            <ul className="max-h-64 space-y-1 overflow-auto rounded-xl bg-background p-2">
              {group.map((item) => (
                <li key={item.id}>
                  <label className="flex items-start gap-2 text-xs">
                    <input
                      type="checkbox"
                      className="mt-0.5"
                      checked={!unticked.has(item.id)}
                      onChange={() => toggle([item.id], unticked.has(item.id))}
                    />
                    <span className="min-w-0 flex-1">
                      <span className="break-all font-mono">{item.what}</span>
                      <span className="text-muted-foreground">: {item.why}</span>
                    </span>
                    {item.size ? <span className="shrink-0 tabular-nums">{readable(item.size)}</span> : null}
                  </label>
                </li>
              ))}
            </ul>
          </div>
        )
      })}
      {items.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            disabled={running || chosen.length === 0}
            onClick={() =>
              action.mutate({
                path: '/cleanup',
                body: { confirm: true, items: chosen.map((item) => item.id) },
              })
            }
          >
            Remove {chosen.length} item(s){size ? `, ${readable(size)}` : ''}
          </Button>
          <Button size="sm" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
        </div>
      )}
    </section>
  )
}
