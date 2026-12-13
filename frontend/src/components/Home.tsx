import { ArrowRight, FolderGit2 } from 'lucide-react'
import { type FormEvent, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { toast } from 'sonner'

import { AtelierMark } from '@/components/AtelierMark'
import { ThemeSwitch } from '@/components/ThemeSwitch'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { api } from '@/lib/api'
import { queryClient, keys, showNotices, useProjects } from '@/lib/queries'
import type { ActionAnswer } from '@/lib/types'

/** Pick a project, or describe a new one (vague is fine: the agents ask). */
export function Home() {
  const projects = useProjects()
  return (
    <div className="mx-auto flex min-h-full max-w-5xl flex-col px-8 py-10">
      <header className="flex items-center justify-between">
        <span className="flex items-center gap-2 text-sm font-medium">
          <AtelierMark className="size-6" />
          Atelier
        </span>
        <ThemeSwitch />
      </header>
      <h1 className="title mt-16 max-w-3xl">From a vague idea to tested, deployed software.</h1>
      <p className="mt-4 max-w-2xl text-muted-foreground">
        The agents guide you through requirements, design, code, tests, deployment, and maintenance. You
        review and approve every step.
      </p>
      <div className="mt-14 grid gap-10 md:grid-cols-[1fr_1.1fr]">
        <section aria-labelledby="projects-title">
          <h2 id="projects-title" className="mb-4 text-sm font-medium text-muted-foreground">
            Your projects
          </h2>
          {projects.isLoading && <p className="text-sm text-muted-foreground">Loading …</p>}
          {projects.error && <p className="text-sm text-destructive">{projects.error.message}</p>}
          {projects.data?.length === 0 && (
            <p className="text-sm text-muted-foreground">No projects yet. Describe your first one.</p>
          )}
          <ul className="space-y-2">
            {projects.data?.map((name) => (
              <li key={name}>
                <Link
                  to={`/projects/${name}`}
                  className="group flex items-center justify-between rounded-xl bg-card px-5 py-4 transition hover:bg-accent"
                >
                  <span className="flex items-center gap-3">
                    <FolderGit2 className="size-4 text-muted-foreground" /> {name}
                  </span>
                  <ArrowRight className="size-4 opacity-0 transition group-hover:opacity-100" />
                </Link>
              </li>
            ))}
          </ul>
        </section>
        <NewProject />
      </div>
    </div>
  )
}

function NewProject() {
  const navigate = useNavigate()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState(false)

  async function create(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    try {
      const answer = await api.post<ActionAnswer>('/projects', { name, description })
      showNotices(answer.notices)
      await queryClient.invalidateQueries({ queryKey: keys.projects })
      navigate(`/projects/${name.trim()}/requirements`)
    } catch (error) {
      toast.error((error as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={create} className="space-y-5 rounded-2xl bg-card p-7">
      <h2 className="text-lg">New project</h2>
      <div className="space-y-2">
        <Label htmlFor="new-name">Name</Label>
        <Input
          id="new-name"
          value={name}
          onChange={(e) => setName(e.target.value.toLowerCase())}
          placeholder="e.g. library-app"
          className="bg-background"
          required
        />
        <p className="text-xs text-muted-foreground">
          Lowercase letters, digits, and dashes (not at the start or end).
        </p>
      </div>
      <div className="space-y-2">
        <Label htmlFor="new-description">What should the software do?</Label>
        <Textarea
          id="new-description"
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="Describe it in your own words. Vague is fine: the agents will ask."
          className="min-h-32 bg-background"
          required
        />
      </div>
      <Button type="submit" disabled={busy || !name.trim() || !description.trim()}>
        Create project
      </Button>
    </form>
  )
}
