import { expect, test } from '@playwright/test'

/**
 * Step 41: a change prepared at once (seeded: the late fee of 1.00 per day in `library-change`,
 * every step done in a preview), reviewed on one page, and accepted with one click.
 */
test('the review page shows every artefact the change touched, and one click accepts it all', async ({
  page,
}) => {
  await page.goto('/projects/library-change/maintenance')
  await expect(page.getByText('Next: Review the whole change')).toBeVisible() // "Waiting for you"
  const review = page.getByRole('region', { name: 'Review of the whole change' })
  await expect(review.getByText('Every step is prepared and its checks passed.')).toBeVisible()
  const labels = ['requirements', 'design', 'code', 'tests', 'deployment']
  for (const [index, label] of labels.entries()) {
    await expect(review.getByRole('article', { name: `Step ${index + 1}: the ${label}` })).toBeVisible()
  }

  const requirements = review.getByRole('article', { name: 'Step 1: the requirements' })
  await expect(requirements.getByText('REQ-004-AC2 changed')).toBeVisible()
  await expect(requirements.getByLabel('Checks')).toContainText('Requirements check')
  const design = review.getByRole('article', { name: 'Step 2: the design' })
  await expect(design.getByLabel('Checks')).toContainText('Design check')
  await expect(design.getByLabel('Trace links')).toContainText('because REQ-004-AC2 changed')
  const code = review.getByRole('article', { name: 'Step 3: the code' })
  await expect(code.getByLabel('Checks')).toContainText('Structure check: matches the design')
  await expect(code.getByText('src/loan_service.py (changed)')).toBeVisible()
  const tests = review.getByRole('article', { name: 'Step 4: the tests' })
  await expect(tests.getByLabel('Checks')).toContainText('Tests: 1 passed')
  // Why the test changed: its trace link back to the changed criterion.
  await expect(tests.getByLabel('Trace links')).toContainText('test_uc04_late_fee verifies REQ-004-AC2')
  const deployment = review.getByRole('article', { name: 'Step 5: the deployment' })
  await expect(deployment.getByText('kept, approved again')).toBeVisible()
  await expect(deployment.getByLabel('Checks')).toContainText('Smoke test')

  // One decision, the developer's own click (R1).
  await review.getByRole('button', { name: 'Accept and approve all' }).first().click()
  // One request accepts five steps and approves five artefacts (git commits in between): on a
  // slow CI machine that took longer than the default 5 s once.
  await expect(page.getByText('No change in progress.')).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('region', { name: 'Chat' }).getByText(/Change C-001 is complete/)).toBeVisible()
  for (const phase of ['P1 Requirements', 'P4 Code', 'P6 Deployment']) {
    await expect(page.getByRole('link', { name: `${phase} approved` })).toBeVisible()
  }
})
