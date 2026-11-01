import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

/** A running job says what it is doing without naming the pipeline's stages. */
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
    failures: [],
    error: null,
    retry_of: '',
  }
}

async function fixtures(page: Page, stage: () => string) {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/sources**', (route) => route.fulfill({ json: SOURCES }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: { jobs: [job(stage())] } }))
  await page.route('**/jobs/job-1', (route) => route.fulfill({ json: job(stage()) }))
}

test('the stage stays under details while the document is being processed', async ({ page }) => {
  let stage = 'ocr'
  await fixtures(page, () => stage)
  await page.goto('/queue?job=job-1')

  await expect(page.getByText('Обрабатываю…')).toBeVisible()
  // Closed `<details>` keeps the stage in the DOM, so assert it is hidden, not absent.
  await expect(page.getByText('Распознавание')).toBeHidden()

  await page.getByText('Подробности обработки').click()
  await expect(page.getByText('Распознавание')).toBeVisible()

  stage = 'indexing'
  await expect(page.getByText('Сохранение')).toBeVisible({ timeout: 10_000 })
})

test('an unknown stage never leaks its token onto the screen', async ({ page }) => {
  await fixtures(page, () => 'transmogrify')
  await page.goto('/queue?job=job-1')

  await page.getByText('Подробности обработки').click()
  await expect(page.getByText('В работе')).toBeVisible()
  await expect(page.getByText('transmogrify')).toHaveCount(0)
})
