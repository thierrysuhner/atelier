import { execSync } from 'node:child_process'

import { expect, type Page, test } from '@playwright/test'

/**
 * Step 31, end to end: the demo's path through the UI, from a new project to a deployment
 * and a change, with the model's answers replayed from tests/llm_cache/ (recorded by
 * tests/flow/test_whole_project.py with the same project and the same answers). Needs Docker.
 */
function dockerRuns(): boolean {
  try {
    execSync('docker info', { stdio: 'ignore', timeout: 10_000 })
    return true
  } catch {
    return false
  }
}

test.skip(!dockerRuns(), 'needs a running Docker')
test.setTimeout(1_800_000)
// A wrong button name fails in a minute, not after the whole test's time.
test.use({ actionTimeout: 60_000 })

const NAME = 'todo-flow'
const DESCRIPTION =
  'A small to-do list for one person, as web pages: add a task with a title, mark a task ' +
  'as done, and see the open tasks. Python with Flask, the tasks in SQLite.'
const CHANGE = 'Change request: a task can also have a due date, and the open tasks are sorted by it.'
const API = `/api/projects/${NAME}`

/** Until no job runs (an agent, the tests, the smoke test). */
async function idle(page: Page, minutes = 20) {
  await expect
    .poll(
      async () => {
        const job = await (await page.request.get(`${API}/job`)).json()
        return job?.status === 'running' ? 'running' : 'idle'
      },
      { timeout: minutes * 60_000, intervals: [1000, 2000, 5000] },
    )
    .toBe('idle')
  const job = await (await page.request.get(`${API}/job`)).json()
  expect(job?.status, job?.error).not.toBe('failed')
}

/** A click that starts a job: until its request is answered (the job is submitted by then),
 * then until no job runs. Seen in CI: half a second after "Start tests" the request was still
 * open, no job ran yet, and the test went on while the tests were being written. */
async function startsJob(page: Page, path: RegExp, click: () => Promise<void>) {
  const [answer] = await Promise.all([
    page.waitForResponse((r) => r.request().method() === 'POST' && path.test(new URL(r.url()).pathname), {
      timeout: 60_000,
    }),
    click(),
  ])
  expect(answer.ok(), `${answer.url()} answered ${answer.status()}`).toBe(true)
  await idle(page)
}

/** The first suggestion for each question: what the recorded flow answered. A question whose
 * answers can all hold (step 51) has checkboxes: ticking only the first sends the same text. */
async function answerQuestions(page: Page) {
  const picked = page.getByRole('radiogroup', { name: /Answer to question/ })
  const ticked = page.getByRole('group', { name: /Answers to question/ })
  const [pick, tick] = [await picked.count(), await ticked.count()]
  expect(pick + tick).toBeGreaterThan(0)
  for (let index = 0; index < pick; index++) {
    await picked.nth(index).getByRole('radio').first().check()
  }
  for (let index = 0; index < tick; index++) {
    await ticked.nth(index).getByRole('checkbox').first().check()
  }
  await startsJob(page, /\/requirements\/answers$/, () =>
    page.getByRole('button', { name: 'Send answers' }).click(),
  )
  await current(page)
}

/** The view after a job, loaded again: it refreshes on its own, but how soon depends on the
 * machine (in CI it took longer than 30 s), and answered questions stay until then. */
async function current(page: Page) {
  await page.reload()
  const questions = page.getByRole('radiogroup', { name: /Answer to question/ }).first()
  await expect(questions.or(page.getByText('REQ-001').first())).toBeVisible({ timeout: 30_000 })
}

async function approve(page: Page, label: RegExp) {
  await page.getByRole('button', { name: label }).click()
  await expect(page.getByRole('button', { name: label })).toHaveCount(0, { timeout: 30_000 })
}

async function start(page: Page, label: RegExp) {
  await startsJob(page, /\/phases\/\w+\/start$/, () => page.getByRole('button', { name: label }).click())
}

test('the demo path: description to deployment and a change, in the UI', async ({ page }) => {
  await page.goto('/')
  await page.getByPlaceholder('e.g. library-app').fill(NAME)
  await page.getByPlaceholder(/Describe it in your own words/).fill(DESCRIPTION)
  await page.getByRole('button', { name: 'Create project' }).click()
  await expect(page).toHaveURL(new RegExp(`/projects/${NAME}`))

  // P1: the analyst's questions, answered with the first suggestion, then the draft.
  await startsJob(page, /\/requirements\/start$/, () =>
    page.getByRole('button', { name: 'Let the analyst read the description' }).click(),
  )
  // As many rounds as the analyst asks (the recorded flow answered each the same way).
  await current(page)
  for (let round = 0; round < 3; round++) {
    const asked = page.getByRole('radiogroup', { name: /Answer to question/ })
    if ((await asked.count()) === 0) break
    await answerQuestions(page)
  }

  await expect(page.getByText('REQ-001').first()).toBeVisible()
  await approve(page, /^Approve (the )?requirements/)

  // P2: the Architect starts with the phase and writes the design.
  await start(page, /^Start design/)
  await page.goto(`/projects/${NAME}/design`)
  await expect(page.getByRole('heading', { name: 'Design', exact: true })).toBeVisible()
  await approve(page, /^Approve (the )?design/)

  // P4: the Developer writes the code from the approved design.
  await start(page, /^Start code/)
  await page.goto(`/projects/${NAME}/code`)
  // Step 40: the Developer's run with its tool calls, our checks' verdicts, and the cost of P4.
  await page.getByText(/^Activity \((?:the last )?\d+\)$/).click()
  const feed = page.getByRole('list', { name: 'Activity' }).first()
  const run = feed.getByRole('listitem').filter({ hasText: 'Developer: Write the code' }).first()
  await run
    .getByText(/\d+ step\(s\): \d+ tool call\(s\)/)
    .first()
    .click()
  await expect(run.getByLabel('a tool the model called').first()).toBeVisible()
  await expect(
    feed.getByText(/Loaded the code in Docker|Structure check|Linter and type checker/).first(),
  ).toBeVisible()
  await expect(
    page.getByRole('link', { name: /^P4 Code/ }).getByLabel(/^cost: \$[\d.]+, \d+ model call/),
  ).toBeVisible()
  await approve(page, /^Approve (the )?code/)

  // P5: the Test Engineer writes the tests; they run in Docker.
  await start(page, /^Start tests/)
  await page.goto(`/projects/${NAME}/tests`)
  await expect(page.getByText(/Last run: \d+ passed, 0 failed/)).toBeVisible()
  await approve(page, /^Approve (the )?tests/)

  // P6: the DevOps agent writes the deployment; the smoke test runs.
  await start(page, /^Start deployment/)
  await page.goto(`/projects/${NAME}/deployment`)
  await expect(page.getByText('It builds, starts, and works.').first()).toBeVisible()
  await approve(page, /^Approve (the )?deployment/)

  // P7: a change request in the chat; the plan carries it through every artefact.
  await start(page, /^Start maintenance/)
  await page.goto(`/projects/${NAME}/maintenance`)
  await page.getByLabel('Your message').fill(CHANGE)
  await startsJob(page, /\/chat$/, () => page.getByRole('button', { name: 'Send' }).click())
  const plan = page.getByRole('region', { name: 'Change plan' })
  const next = async () => {
    const state = await (await page.request.get(`${API}/change`)).json()
    return state === null ? null : state.next
  }
  // After each click: until the change has moved on (a click that starts no job returns
  // before its request is done), then the view loaded again (it refreshes on its own, but
  // how soon depends on the machine). Seen in CI and locally: the same step clicked twice.
  const moved = async (before: unknown) => {
    await idle(page)
    await expect
      .poll(async () => JSON.stringify(await next()), { timeout: 60_000 })
      .not.toBe(JSON.stringify(before))
    await page.reload()
  }
  let step = await next()
  await plan.getByRole('button', { name: 'Approve the plan' }).click()
  await moved(step)
  for (let action = 0; action < 30; action++) {
    step = await next()
    if (step === null) break
    if (step.kind === 'run') {
      await plan.getByRole('button', { name: 'Run this step' }).click()
    } else if (step.kind === 'wait') {
      // The step's proposal, accepted where it waits for the developer. One that removes
      // existing tests (step 50) has no Accept there: the Tests tab shows which, with
      // "Accept anyway". Here the change makes them obsolete (a task now has a due date, and
      // the open list is sorted by it), so they go.
      const waiting = page.getByRole('region', { name: /Waiting for you/ })
      const accept = waiting.getByRole('button', { name: 'Accept', exact: true })
      const weakens = waiting.getByText(/^It weakens \d+ test/)
      await expect(accept.or(weakens).first()).toBeVisible({ timeout: 60_000 })
      if (await accept.count()) {
        await accept.first().click()
      } else {
        const back = page.url()
        await page.goto(`/projects/${NAME}/tests`)
        await expect(page.getByText(/weakens tests that exist now/).first()).toBeVisible()
        await startsJob(page, /\/accept$/, () =>
          page.getByRole('button', { name: 'Accept anyway' }).first().click(),
        )
        await page.goto(back)
      }
    } else if (step.kind === 'approve') {
      await plan.getByRole('button', { name: new RegExp(`^Approve ${step.artefact}`) }).click()
    } else if (step.kind === 'run_tests' || step.kind === 'run_smoke') {
      const label = step.kind === 'run_tests' ? 'Run the tests' : 'Run the smoke test'
      await plan.getByRole('button', { name: label }).click()
    } else if (step.kind === 'adjust' || step.kind === 'bug_fix') {
      await plan.getByRole('button', { name: /^Let the .* fix it$/ }).click()
    } else if (step.kind === 'finish') {
      await plan.getByRole('button', { name: 'Finish the change' }).click()
    } else {
      throw new Error(`The change stopped: ${step.kind} ${step.text}`)
    }
    await moved(step)
  }
  await expect
    .poll(async () => (await (await page.request.get(`${API}/change`)).json()) === null, { timeout: 30_000 })
    .toBe(true)

  // The trace graph shows the new requirement among the others.
  await page.goto(`/projects/${NAME}/trace`)
  await expect(page.getByText('Trace').first()).toBeVisible()
})
