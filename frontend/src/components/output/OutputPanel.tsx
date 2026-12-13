import { CodeView } from '@/components/output/CodeView'
import { DeploymentView } from '@/components/output/DeploymentView'
import { DesignView } from '@/components/output/DesignView'
import { MaintenanceView } from '@/components/output/MaintenanceView'
import { RefinementView } from '@/components/output/RefinementView'
import { RequirementsView } from '@/components/output/RequirementsView'
import { TestsView } from '@/components/output/TestsView'
import { TraceView } from '@/components/output/TraceView'
import type { View } from '@/lib/phases'

/** The open phase's artefact: view, discuss (pick an element for the chat), and edit (R3). */
export function OutputPanel({ name, view }: { name: string; view: View }) {
  switch (view) {
    case 'requirements':
      return <RequirementsView name={name} />
    case 'design':
      return <DesignView name={name} />
    case 'refinement':
      return <RefinementView name={name} />
    case 'code':
      return <CodeView name={name} />
    case 'tests':
      return <TestsView name={name} />
    case 'deployment':
      return <DeploymentView name={name} />
    case 'maintenance':
      return <MaintenanceView name={name} />
    case 'trace':
      return <TraceView name={name} />
  }
}
