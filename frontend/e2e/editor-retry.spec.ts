import { expect, test, type Page } from '@playwright/test'

/**
 * Review of PR #8: Chromium may remember a failed dynamic import and reject it again
 * without fetching the file. These load the editor's module with its first requests
 * aborted (as net::ERR_NETWORK_CHANGED did in CI) and expect the editor in the end.
 */

const code = '/projects/library/code?file=src/loan_service.py&line=10'

async function failFirst(page: Page, times: number) {
  let failed = 0
  await page.route('**/CodeEditor.tsx*', async (route) => {
    if (failed < times) {
      failed += 1
      await route.abort('internetdisconnected')
    } else {
      await route.continue()
    }
  })
  return () => failed
}

test('the editor loads after its module failed to load once', async ({ page }) => {
  const failed = await failFirst(page, 1)
  await page.goto(code)
  await expect(page.locator('.monaco-editor').first()).toBeVisible({ timeout: 20_000 })
  expect(failed()).toBe(1)
})

test('Try again loads the editor after every automatic try failed', async ({ page }) => {
  const failed = await failFirst(page, 3)
  await page.goto(code)
  await expect(page.getByRole('alert')).toContainText('The editor couldn’t be opened.', {
    timeout: 20_000,
  })
  expect(failed()).toBe(3)
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.locator('.monaco-editor').first()).toBeVisible({ timeout: 20_000 })
})
