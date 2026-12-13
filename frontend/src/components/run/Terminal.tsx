import '@xterm/xterm/css/xterm.css'

import { FitAddon } from '@xterm/addon-fit'
import { Terminal as XTerm } from '@xterm/xterm'
import { useEffect, useRef } from 'react'

import { projectPath } from '@/lib/api'
import { useTheme } from '@/lib/theme-context'

/**
 * A command line program of the deployment in a terminal (xterm.js over a websocket): what
 * you type goes to its input when you press Enter, its output comes back. It runs in the
 * sandbox like the rest of the run; closing the terminal stops it.
 */
export function Terminal({ name, service, args }: { name: string; service: string; args: string }) {
  const box = useRef<HTMLDivElement>(null)
  const { theme } = useTheme()

  useEffect(() => {
    if (!box.current) return
    const dark = theme === 'dark'
    const term = new XTerm({
      fontFamily: "'Geist Mono Variable', ui-monospace, Menlo, monospace",
      fontSize: 13,
      convertEol: false,
      cursorBlink: true,
      theme: dark
        ? { background: '#1c1917', foreground: '#f7f7f5', cursor: '#f7f7f5' }
        : { background: '#ffffff', foreground: '#222221', cursor: '#222221' },
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(box.current)
    fit.fit()
    const query = new URLSearchParams({ service_name: service, args })
    const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
    const socket = new WebSocket(
      `${scheme}://${window.location.host}/api${projectPath(name, `/run/terminal?${query}`)}`,
    )
    let line = ''
    socket.onmessage = (event) => term.write(String(event.data))
    socket.onclose = () => term.write('\r\n[closed]\r\n')
    // A line at a time (the program reads lines; there is no terminal device in the sandbox).
    const typing = term.onData((data) => {
      if (socket.readyState !== WebSocket.OPEN) return
      for (const char of data) {
        if (char === '\r') {
          term.write('\r\n')
          socket.send(`${line}\n`)
          line = ''
        } else if (char === '\u007f') {
          if (line) {
            line = line.slice(0, -1)
            term.write('\b \b')
          }
        } else if (char >= ' ') {
          line += char
          term.write(char)
        }
      }
    })
    const resize = new ResizeObserver(() => fit.fit())
    resize.observe(box.current)
    return () => {
      resize.disconnect()
      typing.dispose()
      socket.close()
      term.dispose()
    }
  }, [name, service, args, theme])

  return (
    <div
      ref={box}
      data-testid="run-terminal"
      className="h-80 overflow-hidden rounded-xl border bg-background p-2"
    />
  )
}
