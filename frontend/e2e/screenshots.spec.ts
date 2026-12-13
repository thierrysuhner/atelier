import path from 'node:path'

import { expect, test } from '@playwright/test'

/**
 * The README's screenshots (docs/screenshots), taken from the seeded projects in light mode.
 * Only with SCREENSHOTS=1:  SCREENSHOTS=1 npx playwright test screenshots
 */
test.skip(process.env.SCREENSHOTS !== '1', 'screenshots only on request')
test.use({ viewport: { width: 1440, height: 1000 }, colorScheme: 'light' })

const out = (name: string) => path.resolve(import.meta.dirname, '../../docs/screenshots', name)

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('se-env-theme', 'light'))
})

test('the screenshots', async ({ page }) => {
  await page.goto('/projects/book-club/requirements')
  await expect(page.getByText('Questions from the Requirements Analyst')).toBeVisible()
  await page.screenshot({ path: out('01-requirements-questions.png') })

  await page.goto('/projects/library/design')
  await page.getByRole('tab', { name: 'Class' }).click()
  await expect(page.locator('img[alt="Class diagram"], img').first()).toBeVisible()
  await page.waitForTimeout(800)
  await page.screenshot({ path: out('02-design-class-diagram.png') })
  await page.getByRole('tab', { name: 'Sequence' }).click()
  await page.waitForTimeout(800)
  await page.screenshot({ path: out('03-design-sequence.png') })

  await page.goto('/projects/library/code?file=src/loan_service.py&line=22')
  await expect(page.locator('.monaco-editor').first()).toBeVisible({ timeout: 15_000 })
  await page.waitForTimeout(800)
  await page.screenshot({ path: out('04-code.png') })

  await page.goto('/projects/library/tests')
  await expect(page.getByText(/Last run/)).toBeVisible()
  await page.screenshot({ path: out('05-tests.png') })
  const mutants = page.getByRole('region', { name: 'Mutation testing' })
  await expect(mutants.getByText(/The tests caught \d+ of \d+ mutants/)).toBeVisible()
  await mutants.scrollIntoViewIfNeeded()
  await page.waitForTimeout(300)
  await page.screenshot({ path: out('11-mutation-testing.png') })

  await page.goto('/projects/library/deployment')
  await expect(page.getByText('Deployment check: it matches the design')).toBeVisible()
  await page.screenshot({ path: out('06-deployment.png') })

  await page.goto('/projects/library/trace')
  await Promise.all([
    page.waitForResponse((r) => r.url().includes('/trace/graph?focus=REQ-004')),
    page.getByLabel('Show the graph of').selectOption('REQ-004'),
  ])
  await page.getByLabel('Find an element').fill('LoanService')
  await page.getByLabel('Find an element').press('Enter')
  await page.getByRole('button', { name: 'What would a change reach?' }).click()
  await page.getByTestId('trace-graph').scrollIntoViewIfNeeded()
  await page.waitForTimeout(800)
  await page.screenshot({ path: out('10-trace-graph.png') })
  await page.getByRole('tab', { name: 'From a requirement' }).click()
  await page.getByLabel('Requirement', { exact: true }).selectOption('REQ-004')
  await expect(page.getByText('Design and code')).toBeVisible()
  await page.screenshot({ path: out('07-trace.png') })

  await page.goto('/projects/library-drift/maintenance')
  await expect(page.getByText(/Drift: \d+ difference/).first()).toBeVisible()
  await page.screenshot({ path: out('08-drift.png') })

  await page.goto('/projects/library-change/maintenance')
  const review = page.getByRole('region', { name: 'Review of the whole change' })
  await expect(review.getByText('Every step is prepared and its checks passed.')).toBeVisible()
  await review.scrollIntoViewIfNeeded()
  await page.waitForTimeout(800)
  await page.screenshot({ path: out('12-whole-change.png') })

  await page.goto('/projects/library/maintenance')
  await page.getByText(/History \(\d+ versions\)/).click()
  await page.waitForTimeout(300)
  await page.screenshot({ path: out('09-history.png') })
})
