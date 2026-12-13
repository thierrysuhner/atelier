import { expect, test } from '@playwright/test'

/** Step 24: every phase view on the library example (seeded: everything approved). */

const project = '/projects/library'

test('P1 shows the requirements as a document, a table, and YAML', async ({ page }) => {
  await page.goto(`${project}/requirements`)
  await expect(page.getByText(/Activity \(\d+\)/)).toBeVisible() // what the agents did (R7)
  await expect(page.getByRole('heading', { name: /Requirements: library/ })).toBeVisible()
  await page.getByRole('tab', { name: 'Quick edit' }).click()
  await expect(page.getByLabel('REQ-001 title')).toBeVisible()
})

test('P2 draws the diagrams, and an element becomes the chat’s context', async ({ page }) => {
  await page.goto(`${project}/design`)
  await expect(page.getByRole('heading', { level: 1, name: 'Design' })).toBeVisible()
  await page.getByRole('tab', { name: 'Class' }).click()
  const picker = page.getByLabel('Ask about an element')
  await picker.selectOption('class:LoanService')
  await expect(page).toHaveURL(/element=class%3ALoanService/)
  await expect(page.locator('section[aria-label="Chat"]').getByText('class:LoanService')).toBeVisible()
  await page.getByRole('tab', { name: 'Model' }).click()
  await expect(
    page.getByText('Opening the editor …').or(page.locator('.monaco-editor')).first(),
  ).toBeVisible()
})

test('P3 offers the review and explains how to ask for a change', async ({ page }) => {
  await page.goto(`${project}/refinement`)
  await expect(page.getByRole('button', { name: 'Review design' })).toBeVisible()
  await expect(page.getByText('ask for an alternative')).toBeVisible()
})

test('P4 shows the code in Monaco with its trace tags, and opens a line', async ({ page }) => {
  await page.goto(`${project}/code?file=src/loan_service.py&line=10`)
  await expect(page.getByText('Structure check: the code matches the design')).toBeVisible()
  await expect(page.locator('.monaco-editor').first()).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('button', { name: 'LoanService.borrow' })).toBeVisible()
  await expect(page.locator('.monaco-marked-line')).toHaveCount(1)
  await expect(page.getByRole('button', { name: 'Edit' })).toBeVisible()
})

test('P5 groups the results by use case and can inject a bug', async ({ page }) => {
  await page.goto(`${project}/tests`)
  await expect(page.getByText(/Last run: 2 passed/)).toBeVisible()
  await expect(page.getByText('test_uc04_late_fee')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Run tests' })).toBeEnabled()
  await expect(page.getByRole('button', { name: 'Inject bug' })).toBeEnabled()
})

test('P6 shows the check and the smoke test', async ({ page }) => {
  await page.goto(`${project}/deployment`)
  await expect(page.getByText('Deployment check: it matches the design')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Run smoke test' })).toBeVisible()
  await expect(page.getByText('Run it yourself')).toBeVisible()
})

test('P7 shows that everything matches, and the history', async ({ page }) => {
  await page.goto(`${project}/maintenance`)
  await expect(page.getByText('No change in progress.')).toBeVisible()
  await expect(page.getByText('Design, code, and deployment match')).toBeVisible()
  await page.getByText(/History \(\d+ versions\)/).click()
  await expect(page.getByLabel('Version to go back to')).toBeVisible()
})

test('Trace jumps from a requirement to its diagram and its code line', async ({ page }) => {
  await page.goto(`${project}/trace`)
  await page.getByRole('tab', { name: 'From a requirement' }).click()
  await page.getByLabel('Requirement', { exact: true }).selectOption('REQ-004')
  await expect(page.getByText('Design and code')).toBeVisible()
  await page.getByRole('link', { name: 'Diagram' }).first().click()
  await expect(page).toHaveURL(/\/design\?highlight=/)
  await expect(page.getByText('Highlighted from the trace')).toBeVisible()
  await page.goBack()
  await page.getByRole('tab', { name: 'From a requirement' }).click()
  await page.getByLabel('Requirement', { exact: true }).selectOption('REQ-004')
  await page.getByRole('link', { name: /Open/ }).first().click()
  await expect(page).toHaveURL(/\/(code|tests)\?file=/)
  await expect(page.locator('.monaco-marked-line')).toHaveCount(1, { timeout: 15_000 })
})

test('the trace graph: find an element, see what a change reaches, jump to its code', async ({ page }) => {
  await page.goto(`${project}/trace`)
  await expect(page.getByTestId('trace-graph').locator('canvas').first()).toBeVisible()
  await Promise.all([
    page.waitForResponse((r) => r.url().includes('/trace/graph?focus=REQ-004')),
    page.getByLabel('Show the graph of').selectOption('REQ-004'),
  ])
  const find = page.getByLabel('Find an element')
  await find.fill('LoanService')
  await find.press('Enter')
  const details = page.getByRole('complementary', { name: 'Element' })
  await expect(details.getByText('class:LoanService')).toBeVisible()
  await details.getByRole('button', { name: 'What would a change reach?' }).click()
  await expect(details.getByText(/A change would reach \d+ element/)).toBeVisible()
  await page.getByRole('button', { name: 'Clear what a change would reach' }).click()
  await details.getByRole('link', { name: 'Open' }).click()
  await expect(page).toHaveURL(/\/code\?file=src%2Floan_service\.py&line=\d+/)
})

test('the trace graph can show only some kinds, and the whole project', async ({ page }) => {
  await page.goto(`${project}/trace`)
  await Promise.all([
    page.waitForResponse((r) => r.url().endsWith('/trace/graph')),
    page.getByLabel('Show the graph of').selectOption(''),
  ])
  await page.getByRole('button', { name: 'Methods' }).click()
  await expect(page.getByRole('button', { name: 'Methods' })).toHaveAttribute('aria-pressed', 'false')
  await page.getByLabel('Find an element').fill('REQ-006')
  await page.getByLabel('Find an element').press('Enter')
  await expect(page.getByRole('complementary', { name: 'Element' }).getByText('REQ-006')).toBeVisible()
})

test('P6 shows the system tests by use case, and a failure can be accepted (step 28)', async ({ page }) => {
  await page.goto('/projects/library-system/deployment')
  const section = page.getByRole('region', { name: 'System tests' })
  await expect(section.getByText('Last run: 2 passed, 1 failed.')).toBeVisible()
  await expect(section.getByRole('heading', { name: 'UC-02: Register member' })).toBeVisible()
  await expect(section.getByText('assert 0 == 1')).toBeVisible()
  await expect(section.getByRole('button', { name: 'Run system tests' })).toBeEnabled()
  await expect(section.getByText(/1 system test\(s\) fail/)).toBeVisible()
  await section
    .getByLabel('Why is this acceptable? (system tests)')
    .fill('The mail server is outside the sandbox.')
  await section.getByRole('button', { name: /Accept 1 failure/ }).click()
  await expect(
    section.getByText('Accepted failing system tests: The mail server is outside the sandbox.'),
  ).toBeVisible()
})

test('P5 shows a property test with its smallest failing input (step 29)', async ({ page }) => {
  await page.goto('/projects/library-system/tests')
  const results = page.getByRole('region', { name: 'Test results' })
  await expect(results.getByText('property', { exact: true })).toBeVisible()
  await expect(results.getByText('Smallest failing input:')).toBeVisible()
  await expect(results.getByText('Smallest failing input (found by shrinking):')).toBeVisible()
  await expect(results.locator('code', { hasText: 'days=1' }).first()).toBeVisible()
})

test('P6 prepares the deployment for the cloud; Pages says why it does not fit (step 30)', async ({
  page,
}) => {
  await page.goto('/projects/library-system/deployment')
  const cloud = page.getByRole('region', { name: 'Prepare for the cloud' })
  await expect(cloud.getByRole('checkbox', { name: 'GitHub Pages (static sites only)' })).toBeDisabled()
  await expect(cloud.getByText(/serves only static files/)).toBeVisible()
  await cloud.getByRole('checkbox', { name: 'Render (Blueprint)' }).check()
  await cloud.getByRole('button', { name: /Prepare/ }).click()
  // The deployment is a draft here, so the files are written at once (approved: a proposal).
  await expect(page.getByText(/Prepared: Render \(Blueprint\)/)).toBeVisible()
  await expect(cloud.getByText('prepared', { exact: true })).toBeVisible()
  await expect(cloud.getByText('The cloud files match the compose file.')).toBeVisible()
})
