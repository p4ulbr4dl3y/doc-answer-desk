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
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    // `--host 127.0.0.1` is not sugar: `vite preview` binds `localhost`, which Node resolves
    // to `::1` first, so the SPA never answers on the IPv4 address `baseURL` and `url` name.
    // The wait then burns the whole timeout against a server that is up.
    command:
      'npm run build && npm run preview -- --port 4173 --strictPort --host 127.0.0.1',
    url: 'http://127.0.0.1:4173',
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
  },
})
