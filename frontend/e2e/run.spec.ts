import { execSync } from 'node:child_process'

import { expect, test } from '@playwright/test'

/** Step 26: run the deployment inside the environment (needs Docker). */
function dockerRuns(): boolean {
  try {
    execSync('docker info', { stdio: 'ignore', timeout: 10_000 })
    return true
  } catch {
    return false
  }
}

test.skip(!dockerRuns(), 'needs a running Docker')
test.setTimeout(300_000)

test('run the library, use it inside the environment, read its log, stop it', async ({ page }) => {
  await page.goto('/projects/library/deployment')
  const panel = page.getByRole('region', { name: 'Run it' })
  await expect(panel.getByText('no internet')).toBeVisible()
  // Starting a run changes Docker's network, and Chrome cancels the requests still in
  // flight (net::ERR_NETWORK_CHANGED): the editor finishes loading first (review of PR #8).
  await expect(page.locator('.monaco-editor').first()).toBeVisible({ timeout: 30_000 })
  await panel.getByRole('button', { name: 'Run', exact: true }).click()
  const app = page.frameLocator('iframe[title="The running software"]')
  await expect(page.locator('iframe[title="The running software"]')).toBeVisible({ timeout: 240_000 })
  await expect(app.locator('body')).not.toBeEmpty({ timeout: 30_000 })
  await expect(panel.getByRole('button', { name: /app-server: running/ })).toBeVisible()
  await expect(page.getByLabel('Log of app-server')).not.toHaveText('…', { timeout: 30_000 })

  // Step 27: what was done is recorded, and a bug report can point at it.
  await expect(panel.getByLabel('Recording').getByText(/^Recording: S\d+/)).toBeVisible()
  const sessions = page.getByRole('region', { name: 'Recorded sessions' })
  const step = sessions.getByRole('checkbox', { name: /GET \/books → 200/ }).first()
  await expect(step).toBeVisible({ timeout: 30_000 })
  await step.check()
  await sessions.getByRole('button', { name: 'Report a bug' }).click()
  // Step 51 (KS5): the placeholder is selected, so typing replaces it.
  const message = page.getByLabel('Your message')
  await expect(message).toHaveValue(/^Bug: @S\d+#\d+ — what went wrong, and what you expected$/)
  // The selection is set in the next animation frame: on a busy machine a single read came
  // too early (found on 2026-12-10, with the fast suite running beside it).
  await expect
    .poll(() =>
      message.evaluate((field: HTMLTextAreaElement) =>
        field.value.slice(field.selectionStart, field.selectionEnd),
      ),
    )
    .toBe('what went wrong, and what you expected')
  await panel.getByRole('button', { name: 'Pause' }).click()
  await expect(panel.getByText(/^Recording paused/)).toBeVisible()
  await panel.getByRole('button', { name: 'Stop' }).click()
  await expect(panel.getByRole('button', { name: 'Run', exact: true })).toBeVisible({ timeout: 120_000 })
})
