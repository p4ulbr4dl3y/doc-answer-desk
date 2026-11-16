import { defineConfig } from '@playwright/test'

// Hermetic counterpart of playwright.config.ts: no webServer, no mocked API. Both the SPA
// (preview on 4173) and the API (8000) are expected to be running already — start them
// with `make api` / `npm run preview` before `make ui-e2e-fullstack`.
export default defineConfig({
  testDir: './e2e',
  testMatch: /fullstack\.spec\.ts/,
  fullyParallel: false,
  retries: 0,
  reporter: 'list',
  use: {
    baseURL: process.env.OCRAG_WEB_URL ?? 'http://127.0.0.1:4173',
    trace: 'on-first-retry',
  },
})
