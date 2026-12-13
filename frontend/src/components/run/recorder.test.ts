/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { reference } from '@/lib/chat-draft'

// The script itself, as the gateway serves it (outside the frontend, so not imported).
const source = readFileSync(resolve(process.cwd(), '../app/tools/recorder.js'), 'utf8')

/** Step 27: the recorder the gateway adds to every page of a run. */
describe('the recorder', () => {
  let sent: Record<string, unknown>[]

  beforeEach(() => {
    vi.useFakeTimers()
    sent = []
    delete (window as { __seEnvRecorder?: boolean }).__seEnvRecorder
    Object.defineProperty(navigator, 'sendBeacon', {
      configurable: true,
      value: (_url: string, body: Blob) => {
        void body.text().then((text) => sent.push(...JSON.parse(text)))
        return true
      },
    })
    document.title = 'Library'
    document.body.innerHTML = `
      <form id="lend" action="/loans" method="post">
        <label for="member">Member</label><input id="member" name="member">
        <input id="password" name="password" type="password">
        <button type="submit"><svg></svg><span>Lend</span></button>
      </form>`
    window.eval(source)
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  async function flush() {
    await vi.advanceTimersByTimeAsync(500)
    await vi.waitFor(() => expect(sent.length).toBeGreaterThan(0))
  }

  it('records the page, readable clicks and inputs, and masks secrets', async () => {
    const member = document.getElementById('member') as HTMLInputElement
    member.value = 'M-7'
    member.dispatchEvent(new Event('change', { bubbles: true }))
    const password = document.getElementById('password') as HTMLInputElement
    password.value = 'hunter2'
    password.dispatchEvent(new Event('change', { bubbles: true }))
    document.querySelector('span')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flush()
    const kinds = sent.map((e) => e.kind)
    expect(kinds).toEqual(['page', 'input', 'input', 'click', 'submit'])
    expect(sent[0].title).toBe('Library')
    expect(sent[1]).toMatchObject({ target: 'field (text) "Member" #member', value: 'M-7' })
    expect(sent[2].value).toBe('•••')
    expect(JSON.stringify(sent)).not.toContain('hunter2')
    expect(sent[3].target).toBe('button "Lend"') // the button, not the span inside it
    expect(sent[4]).toMatchObject({ action: '/loans', method: 'POST' })
  })

  it('records errors the page reports and requests that fail', async () => {
    console.error('could not load the books')
    window.dispatchEvent(
      new ErrorEvent('error', { message: 'x is undefined', filename: 'http://a/app.js', lineno: 3 }),
    )
    await flush()
    expect(sent).toContainEqual(
      expect.objectContaining({ kind: 'console-error', message: 'could not load the books' }),
    )
    expect(sent).toContainEqual(
      expect.objectContaining({ kind: 'error', message: 'x is undefined', where: 'app.js:3' }),
    )
  })
})

describe('references to recorded steps', () => {
  it('names one step, a range, or the whole session', () => {
    expect(reference('S3', [])).toBe('@S3')
    expect(reference('S3', [12])).toBe('@S3#12')
    expect(reference('S3', [14, 10, 12])).toBe('@S3#10-14')
  })
})
