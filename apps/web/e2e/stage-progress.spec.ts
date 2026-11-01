import { expect, test } from '@playwright/test'

/** A long OCR is visible as a stage, not as a spinner on a frozen counter. */
const ME = { kind: 'local', scopes: ['*'] }
const DOCUMENTS = { namespace: 'default', documents: [], total: 0, next_after: null }
const SOURCES = { namespace: 'default', sources: [], connector: '', location: '' }

function job(stage: string) {
  return {
    job_id: 'job-1',
    state: 'running',
    stage,
    processed: 0,
    total: 1,
    current: 'scan.pdf',
    created_at: '2026-11-01T08:00:00Z',
    started_at: '2026-11-01T08:00:01Z',
    finished_at: null,
    kind: 'upload',
    targets: ['scan.pdf'],
    documents: [],
  }
}

test('the stage changes while the document is being processed', async ({ page }) => {
  let stage = 'ocr'

  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/sources**', (route) => route.fulfill({ json: SOURCES }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: { jobs: [job(stage)] } }))

  await page.goto('/queue')
  await expect(page.getByText('Распознавание')).toBeVisible()

  stage = 'indexing'
  await expect(page.getByText('Сохранение')).toBeVisible({ timeout: 10_000 })
})

test('an unknown stage never leaks its token onto the screen', async ({ page }) => {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/sources**', (route) => route.fulfill({ json: SOURCES }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: { jobs: [job('transmogrify')] } }))

  await page.goto('/queue')

  await expect(page.getByText('В работе')).toBeVisible()
  await expect(page.getByText('transmogrify')).toHaveCount(0)
})
