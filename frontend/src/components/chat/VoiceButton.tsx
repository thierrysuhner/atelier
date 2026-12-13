import { LoaderCircle, Mic, Square } from 'lucide-react'
import { type ReactNode, useRef, useState } from 'react'
import { toast } from 'sonner'
import { useMicrophone, VoiceBeam } from 'voice-glow'

import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { ApiError } from '@/lib/api'
import { useTheme } from '@/lib/theme-context'

/**
 * The brand color for the beam, from the theme (theme.css --brand). In dark mode it's a
 * color-mix(), which voice-glow can't read: a canvas turns any CSS color into #rrggbb.
 */
function brandColors(): string[] {
  const probe = document.createElement('span')
  probe.style.color = 'var(--brand)'
  document.body.appendChild(probe)
  const computed = getComputedStyle(probe).color
  probe.remove()
  const context = document.createElement('canvas').getContext('2d')
  if (!context) return ['#8c6057', '#d9b8ae', '#8c6057']
  context.fillStyle = computed
  const brand = context.fillStyle.startsWith('#') ? context.fillStyle : '#8c6057'
  return [brand, '#d9b8ae', brand]
}

type Phase = 'idle' | 'recording' | 'transcribing'

/**
 * Voice input (step 23): click to speak, click again to stop. The recording is turned into
 * text on this computer (POST /api/transcribe, faster-whisper) and handed to `onText`; it is
 * never sent on its own. While it records, voice-glow shows the microphone level around
 * the field (`children`).
 */
export function VoiceButton({ children, onText }: { children: ReactNode; onText: (text: string) => void }) {
  const mic = useMicrophone()
  const { theme } = useTheme()
  const [phase, setPhase] = useState<Phase>('idle')
  const recorder = useRef<MediaRecorder | null>(null)
  const chunks = useRef<Blob[]>([])

  async function start() {
    const stream = await mic.start()
    if (!stream) {
      toast.error(
        mic.state === 'denied'
          ? 'The browser may not use the microphone. Allow it in the address bar, then try again.'
          : 'No microphone is available.',
      )
      return
    }
    chunks.current = []
    const media = new MediaRecorder(stream)
    media.ondataavailable = (event) => event.data.size && chunks.current.push(event.data)
    media.onstop = () => void transcribe(new Blob(chunks.current, { type: media.mimeType }))
    media.start()
    recorder.current = media
    setPhase('recording')
  }

  function stop() {
    recorder.current?.stop()
    recorder.current = null
    mic.stop()
    setPhase('transcribing')
  }

  async function transcribe(audio: Blob) {
    try {
      const response = await fetch('/api/transcribe', {
        method: 'POST',
        headers: { 'Content-Type': audio.type || 'application/octet-stream' },
        body: audio,
      })
      const data = await response.json()
      if (!response.ok) throw new ApiError(response.status, data?.detail?.message ?? 'Not understood.')
      if (data.text) onText(data.text)
      else toast.info('Nothing was understood. Please try again, a little closer to the microphone.')
    } catch (error) {
      toast.error((error as Error).message)
    } finally {
      setPhase('idle')
    }
  }

  const unsupported = !mic.supported || typeof MediaRecorder === 'undefined'
  const label =
    phase === 'recording' ? 'Stop and turn it into text' : unsupported ? 'This browser can’t record' : 'Speak'

  return (
    <>
      <div className="min-w-0 flex-1">
        <VoiceBeam
          stream={phase === 'recording' ? mic.stream : null}
          active={phase === 'recording'}
          theme={theme}
          colors={brandColors()}
          type="pill"
        >
          {children}
        </VoiceBeam>
      </div>
      <Tooltip>
        <TooltipTrigger asChild>
          <span>
            <Button
              size="icon"
              variant={phase === 'recording' ? 'brand' : 'secondary'}
              aria-label={label}
              aria-pressed={phase === 'recording'}
              disabled={unsupported || phase === 'transcribing'}
              onClick={() => (phase === 'recording' ? stop() : void start())}
            >
              {phase === 'recording' ? (
                <Square />
              ) : phase === 'transcribing' ? (
                <LoaderCircle className="animate-spin" />
              ) : (
                <Mic />
              )}
            </Button>
          </span>
        </TooltipTrigger>
        <TooltipContent>{phase === 'transcribing' ? 'Turning it into text …' : label}</TooltipContent>
      </Tooltip>
    </>
  )
}
