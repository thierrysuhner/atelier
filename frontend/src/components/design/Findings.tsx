import { Wrench } from 'lucide-react'
import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useAction, useJob } from '@/lib/queries'

export interface Finding {
  id: string
  severity: 'high' | 'medium' | 'low'
  type: string
  elements: string[]
  explanation: string
  suggested_fix: string
}

const SEVERITY: Record<Finding['severity'], string> = {
  high: 'bg-destructive',
  medium: 'bg-warning',
  low: 'bg-muted-foreground/50',
}

/**
 * A reviewer's findings, each with Fix and Ignore: the Design Reviewer's (the Architect
 * proposes the fix) and, since step 62, the Requirements Reviewer's (`path`
 * `/requirements/findings`: the Requirements Analyst proposes it).
 */
export function Findings({
  name,
  findings,
  canFix,
  fixReason,
  proposalId,
  path = '/design/findings',
}: {
  name: string
  findings: Finding[]
  canFix: boolean
  fixReason: string
  proposalId?: string
  path?: string
}) {
  const action = useAction(name)
  const job = useJob(name)
  const running = job.data?.status === 'running'
  const [reasons, setReasons] = useState<Record<string, string>>({})
  // KS6: Ignore asks for the reason first; the box stood under every finding, and a click
  // on Ignore acted at once, so the reason was easily lost.
  const [asking, setAsking] = useState<string | null>(null)
  if (!findings.length) return <p className="text-sm text-muted-foreground">No findings.</p>
  const fix = (ids: string[]) =>
    action.mutate({
      path: `${path}/fix`,
      body: { finding_ids: ids, proposal_id: proposalId ?? null },
    })
  return (
    <div className="space-y-3">
      {fixReason && <p className="text-xs text-muted-foreground">{fixReason}</p>}
      {findings.map((finding) => (
        <div key={finding.id} className="space-y-2 rounded-xl bg-background p-4">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className={`size-2 rounded-full ${SEVERITY[finding.severity]}`} aria-hidden />
            <span className="font-medium">{finding.id}</span>
            <span className="text-muted-foreground">
              {finding.severity} | {finding.type.replaceAll('_', ' ')}
            </span>
            {finding.elements.map((element) => (
              <code key={element} className="chip-glass font-mono">
                {element}
              </code>
            ))}
          </div>
          <p className="text-sm">{finding.explanation}</p>
          <p className="text-sm text-muted-foreground">
            <em>Suggested fix:</em> {finding.suggested_fix}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" disabled={!canFix || running} onClick={() => fix([finding.id])}>
              <Wrench /> Fix
            </Button>
            {asking !== finding.id && (
              <Button size="sm" variant="ghost" disabled={running} onClick={() => setAsking(finding.id)}>
                Ignore …
              </Button>
            )}
          </div>
          {asking === finding.id && (
            <form
              className="flex flex-wrap items-center gap-2"
              onSubmit={(event) => {
                event.preventDefault()
                action.mutate({
                  path: `${path}/ignore`,
                  body: {
                    finding_id: finding.id,
                    reason: reasons[finding.id] ?? '',
                    proposal_id: proposalId ?? null,
                  },
                })
                setAsking(null)
              }}
            >
              <Input
                autoFocus
                aria-label={`Reason for ignoring ${finding.id}`}
                placeholder="Why it can be ignored (optional)"
                value={reasons[finding.id] ?? ''}
                onChange={(e) => setReasons((r) => ({ ...r, [finding.id]: e.target.value }))}
                className="h-8 max-w-96 flex-1 bg-card"
              />
              <Button size="sm" type="submit" variant="secondary" disabled={running}>
                Ignore it
              </Button>
              <Button size="sm" type="button" variant="ghost" onClick={() => setAsking(null)}>
                Cancel
              </Button>
            </form>
          )}
        </div>
      ))}
      {findings.length > 1 && (
        <Button
          size="sm"
          variant="secondary"
          disabled={!canFix || running}
          onClick={() => fix(findings.map((f) => f.id))}
        >
          Fix all {findings.length}
        </Button>
      )}
    </div>
  )
}
