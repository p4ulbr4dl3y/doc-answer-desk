import { expect, test } from '@playwright/test'

// Full-stack smoke: the real bundle against a real API. Unlike the rest of the suite, no
// `page.route` mocking — every request reaches the backend named by `OCRAG_API`. Run with
// `make ui-e2e-fullstack` after `make api` (or any stack exposing :8000 and :4173).
//
// Skipped unless `OCRAG_FULLSTACK=1`, so the default `make ui-e2e` stays hermetic.

test.skip(process.env.OCRAG_FULLSTACK !== '1', 'set OCRAG_FULLSTACK=1 with a live stack')

test('the workspace renders against a real backend', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Что найти в документах?' })).toBeVisible()
  // The corpus count comes from the real API, not a fixture: if the shell renders, the
  // contract between client and server survived the build.
  await expect(page.getByText(/Документов пока нет\.|документ/)).toBeVisible()
})

test('the API info endpoint is reachable through the proxy', async ({ request }) => {
  const response = await request.get('/info')
  expect(response.ok()).toBeTruthy()
  const body = await response.json()
  expect(body).toHaveProperty('corpus')
  expect(body).toHaveProperty('stages')
})
