import { expect, test } from '@playwright/test'

/**
 * Voice input (step 23). The page gets a synthetic microphone (a Web Audio tone), so the
 * test needs no hardware and no permission; the transcription is answered by the test.
 */
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = async () => {
      const context = new AudioContext()
      const tone = context.createOscillator()
      const output = context.createMediaStreamDestination()
      tone.connect(output)
      tone.start()
      return output.stream
    }
  })
})

test('dictated text lands in the field, unsent (R1)', async ({ page }) => {
  let received = 0
  await page.route('**/api/transcribe', async (route) => {
    received = route.request().postDataBuffer()?.length ?? 0
    await route.fulfill({ json: { text: 'The late fee is one euro per day.', language: 'en' } })
  })
  await page.goto('/projects/e2e-demo/requirements')
  const chat = async () => (await (await page.request.get('/api/projects/e2e-demo/chat')).json()).length
  const before = await chat()
  await page.getByRole('button', { name: 'Speak' }).click()
  const stop = page.getByRole('button', { name: 'Stop and turn it into text' })
  await expect(stop).toHaveAttribute('aria-pressed', 'true')
  await page.waitForTimeout(800)
  await stop.click()
  await expect(page.getByLabel('Your message')).toHaveValue('The late fee is one euro per day.')
  expect(received).toBeGreaterThan(0) // the recording went to this computer's API
  expect(await chat()).toBe(before) // nothing was sent on its own
})
