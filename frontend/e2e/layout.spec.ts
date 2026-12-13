import { expect, test } from '@playwright/test'

/** Step 23: the layout, light and dark mode, a new project, and the chat's job states. */

test('a new project opens on P1 with the next card marked', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toContainText('From a vague idea')
  await page.getByLabel('Name').fill('e2e-demo')
  await page.getByLabel('What should the software do?').fill('A small to-do app.')
  await page.getByRole('button', { name: 'Create project' }).click()

  await expect(page).toHaveURL(/\/projects\/e2e-demo\/requirements$/)
  const phases = page.getByRole('navigation', { name: 'Phases' })
  for (const label of [
    'Requirements',
    'Design',
    'Refinement',
    'Code',
    'Tests',
    'Deployment',
    'Maintenance',
  ]) {
    await expect(phases.getByRole('link', { name: new RegExp(label) })).toBeVisible()
  }
  await expect(page.getByRole('heading', { level: 1, name: 'Requirements' })).toBeVisible()
  const start = page.getByRole('button', { name: 'Let the analyst read the description' })
  await expect(start).toBeVisible()
  // The border beam: exactly one, around the card to act on next.
  await expect(page.locator('[data-beam]')).toHaveCount(1)
  await expect(page.locator('[data-beam]')).toContainText('Let the analyst read the description')
})

test('light and dark mode both render, with the tokens of theme.css', async ({ page }) => {
  await page.goto('/projects/e2e-demo/requirements')
  const background = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor)
  const theme = page.getByRole('button', { name: 'Light or dark mode' })

  await theme.click()
  await page.getByRole('menuitemradio', { name: 'Light' }).click()
  await expect(page.locator('html')).not.toHaveClass(/dark/)
  expect(await background()).toBe('rgb(255, 255, 255)')
  const pill = page.getByRole('link', { name: /P1/ })
  await expect(pill).toHaveCSS('background-color', 'rgb(22, 15, 12)') // the black pill #160F0C

  await theme.click()
  await page.getByRole('menuitemradio', { name: 'Dark' }).click()
  await expect(page.locator('html')).toHaveClass(/dark/)
  expect(await background()).toBe('rgb(28, 25, 23)')
  await expect(pill).toHaveCSS('background-color', 'rgb(247, 247, 245)') // inverted in dark mode

  await page.reload() // the choice is remembered
  await expect(page.locator('html')).toHaveClass(/dark/)
})

test('a message goes to the chat; a failed answer says why and offers Retry (R8)', async ({ page }) => {
  await page.goto('/projects/e2e-demo/requirements')
  const field = page.getByLabel('Your message')
  await field.fill('Which requirement covers deleting a task?')
  await field.press('Enter')
  await expect(page.getByText('Which requirement covers deleting a task?')).toBeVisible()
  await expect(field).toHaveValue('')
  // No recorded answer in this run's cache: the job fails with a readable message.
  const failure = page.getByRole('alert')
  await expect(failure).toContainText('failed', { timeout: 30_000 })
  await expect(failure.getByRole('button', { name: 'Retry' })).toBeVisible()
  await failure.getByRole('button', { name: 'Dismiss' }).click()
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('the chat can be made wider, and “Waiting for you” folds away (both remembered)', async ({ page }) => {
  await page.goto('/projects/e2e-demo/requirements')
  const chat = page.locator('section[aria-label="Chat"]')
  const before = (await chat.boundingBox())!.width
  const handle = page.getByRole('separator', { name: 'Width of the chat' })
  const box = (await handle.boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  await page.mouse.down()
  await page.mouse.move(box.x + 200, box.y + box.height / 2, { steps: 5 })
  await page.mouse.up()
  expect((await chat.boundingBox())!.width).toBeGreaterThan(before + 150)
  await handle.focus()
  await page.keyboard.press('Home') // the keyboard works too
  expect((await chat.boundingBox())!.width).toBeLessThan(before)

  const toggle = page.getByRole('button', { name: /Waiting for you/ })
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await expect(page.locator('#approvals-list')).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('button', { name: /Waiting for you/ })).toHaveAttribute(
    'aria-expanded',
    'false',
  )
  await page.getByRole('button', { name: /Waiting for you/ }).click()
})

test('long words in chat messages wrap instead of scrolling sideways', async ({ page }) => {
  await page.goto('/projects/e2e-demo/requirements')
  const long = 'test:tests/test_catalog.py::test_uc01_add_book_in_catalogue_and_available_' + 'x'.repeat(120)
  await page.getByLabel('Your message').fill(long)
  await page.getByLabel('Your message').press('Enter')
  await expect(page.getByText(long.slice(0, 40))).toBeVisible()
  const list = page.locator('section[aria-label="Chat"] > div').first()
  const { scroll, client } = await list.evaluate((el) => ({ scroll: el.scrollWidth, client: el.clientWidth }))
  expect(scroll).toBeLessThanOrEqual(client)
})
