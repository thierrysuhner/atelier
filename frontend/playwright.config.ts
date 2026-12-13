import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'

import { defineConfig } from '@playwright/test'

// Its own API and UI on their own ports, with a throwaway workspace folder and no model:
// LLM answers are replayed from tests/llm_cache, so an agent call either replays a recorded
// answer or fails with a readable message, and never costs money.
const scratch = mkdtempSync(path.join(tmpdir(), 'se-env-e2e-'))
const API_PORT = 8765
const UI_PORT = 5174

export default defineConfig({
  testDir: './e2e',
  // The project the specs share is created by layout.spec.ts, which runs first.
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: `http://127.0.0.1:${UI_PORT}`,
    channel: 'chrome', // the installed Google Chrome: no browser download
    viewport: { width: 1440, height: 900 },
    trace: 'retain-on-failure',
  },
  webServer: [
    {
      // The library example (everything approved), then the API.
      command: '.venv/bin/python -m tests.e2e_seed && .venv/bin/python -m app.api',
      cwd: '..',
      url: `http://127.0.0.1:${API_PORT}/api/projects`,
      env: {
        SE_ENV_PORT: String(API_PORT),
        WORKSPACES_DIR: path.join(scratch, 'workspaces'),
        LOGS_DIR: path.join(scratch, 'logs'),
        LLM_CACHE_MODE: 'replay',
        // The recorded answers (read only in replay): the demo path replays the whole-project
        // flow's answers (step 31); anything not recorded fails with a readable message.
        LLM_CACHE_DIR: path.resolve(import.meta.dirname, '..', 'tests', 'llm_cache'),
        LLM_TRACING: 'off',
        // The recorded flow has no design review and no automatic look for conflicts (their
        // rules have their own tests).
        DESIGN_REVIEW_REQUIRED: '0',
        REQUIREMENTS_AUTO_REVIEW: '0',
        SCREENSHOTS: process.env.SCREENSHOTS ?? '',
      },
      reuseExistingServer: false,
    },
    {
      command: `npx vite --port ${UI_PORT} --strictPort --bypass-lock`,
      url: `http://127.0.0.1:${UI_PORT}`,
      env: { SE_ENV_API: `http://127.0.0.1:${API_PORT}` },
      reuseExistingServer: false,
    },
  ],
})
