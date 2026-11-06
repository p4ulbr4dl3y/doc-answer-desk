import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

/**
 * A running job says what it is doing in words, without naming the pipeline's stages. The
 * entry opens in place from `?job=`, so there is no second disclosure to unfold: the stage
 * sits in the entry's own machinery list, under «этап».
 */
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

test('the stage is said in words while the document is being processed', async ({ page }) => {
  let stage = 'ocr'
  await fixtures(page, () => stage)
  await page.goto('/queue?job=job-1')

  await expect(page.getByText('Обрабатываю…')).toBeVisible()
  // The row's own line says the stage while it runs, and the opened entry says it once more
  // in the machinery list: the same words in the two places that ask "what is it doing".
  await expect(page.getByRole('button', { name: /· Распознавание текста/ })).toBeVisible()
  await expect(
    page.getByRole('definition').filter({ hasText: 'Распознавание текста' }),
  ).toBeVisible()

  stage = 'indexing'
  await expect(page.getByRole('definition').filter({ hasText: 'Сохранение' })).toBeVisible({
    timeout: 10_000,
  })
})

test('an unknown stage never leaks its token onto the screen', async ({ page }) => {
  await fixtures(page, () => 'transmogrify')
  await page.goto('/queue?job=job-1')

  // A token the screen has no words for becomes the neutral «В работе», in the entry that
  // `?job=` already opened.
  await expect(page.getByRole('definition').filter({ hasText: 'В работе' })).toBeVisible()
  await expect(page.getByText('transmogrify')).toHaveCount(0)
})
