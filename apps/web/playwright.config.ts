import { defineConfig, devices } from '@playwright/test'

// The UI e2e suite drives the built SPA with intercepted API responses: it proves the
// workspace renders and navigates, not that the backend answers. Full-stack flows stay in
// `tests/e2e/*.py`, where a real pipeline and OCR fixtures live (ADR-0030).
export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? 'github' : 'list',
  use: {
    baseURL: 'http://127.0.0.1:4173',
    trace: 'on-first-retry',
  },
  // Two projects, one browser: the flows and the picture stand. The stand photographs the
  // screens and keeps no committed baselines — a missing snapshot counts as a failure, so
  // letting it into the flow run would paint every CI run red and mean nothing (ADR-0068).
  // `make ui-e2e` drives `chromium`; `make ui-screens` drives `screens`.
  //
  // The stand names its files after the browser rather than after the project, which is what
  // `e2e/screens/collect.mjs` reads: the catalogue says which screen, the browser says which
  // engine drew it, and the project name is a detail of this file.
  projects: [
    { name: 'chromium', testIgnore: /screens\.spec\.ts/, use: { ...devices['Desktop Chrome'] } },
    {
      name: 'screens',
      testMatch: /screens\.spec\.ts/,
      use: { ...devices['Desktop Chrome'] },
      snapshotPathTemplate: '{testDir}/{testFilePath}-snapshots/{arg}-chromium-{platform}{ext}',
    },
  ],
  webServer: {
    // `--host 127.0.0.1` is not sugar: `vite preview` binds `localhost`, which Node resolves
    // to `::1` first, so the SPA never answers on the IPv4 address `baseURL` and `url` name.
    // The wait then burns the whole timeout against a server that is up.
    command: 'npm run build && npm run preview -- --port 4173 --strictPort --host 127.0.0.1',
    url: 'http://127.0.0.1:4173',
    // Never reuse an ordinary preview that might proxy missed fixtures to a live API.
    reuseExistingServer: false,
    env: { OCRAG_E2E_ISOLATE: '1' },
    timeout: 180_000,
  },
})
