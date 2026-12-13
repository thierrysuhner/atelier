import { type OrbState, ThinkingOrb } from 'thinking-orbs'

/** The thinking orb in the colors of the theme (it follows the .dark class by itself). */
export function AgentOrb({
  state,
  size = 20,
  paused = false,
}: {
  state: OrbState
  size?: 20 | 32 | 64
  paused?: boolean
}) {
  return <ThinkingOrb state={state} size={size} paused={paused} theme="auto" aria-hidden="true" />
}
