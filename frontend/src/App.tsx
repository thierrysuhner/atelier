import { Navigate, Route, Routes, useParams } from 'react-router'

import { Home } from './components/Home'
import { Workspace } from './components/Workspace'
import { currentView, isView } from './lib/phases'
import { useProject } from './lib/queries'

/** The project, the phase view, and what's selected live in the URL (reload, back button). */
export function App() {
  return (
    <Routes>
      <Route path="/" element={<Home />} />
      <Route path="/projects/:name" element={<ToCurrentPhase />} />
      <Route path="/projects/:name/:view" element={<WorkspaceRoute />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}

function ToCurrentPhase() {
  const { name } = useParams()
  const project = useProject(name)
  if (project.error) return <Navigate to="/" replace />
  if (!project.data) return null
  return <Navigate to={`/projects/${name}/${currentView(project.data)}`} replace />
}

function WorkspaceRoute() {
  const { name, view } = useParams()
  if (!name || !isView(view)) return <Navigate to={name ? `/projects/${name}` : '/'} replace />
  return <Workspace name={name} view={view} />
}
