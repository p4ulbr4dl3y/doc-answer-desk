import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

/** A retry is a new job: the failed parent stays in history, the child opens. */
const ME = { kind: 'local', scopes: ['*'] }
const EMPTY_DOCUMENTS = { namespace: 'default', documents: [], total: 0, next_after: null }
const EMPTY_SOURCES = { namespace: 'default', sources: [], connector: '', location: '' }
const INFO = {
  namespace: 'default',
  corpus: 'default',
  corpus_version: '1',
  index_hash: 'hash',
  pipeline_hash: 'hash',
  stages: [],
}
const CREATED = '2026-11-01T08:00:00Z'
const UPLOAD = {
  source: 'upload://abc',
  document_id: 'doc-1',
  source_name: 'scan.pdf',
  title: 'Акт',
  pages: 1,
  chunks: 2,
  namespace: 'default',
}
const FAILED = {
  job_id: 'job-1',
  state: 'partial',
  kind: 'upload',
  targets: ['scan.pdf'],
  current: '',
  stage: '',
  total: 2,
  processed: 2,
  error: null,
  retry_of: '',
  failures: [{ target: 'scan.pdf', error: 'OcrFailed: скан не распознан' }],
  created_at: CREATED,
  started_at: CREATED,
  finished_at: CREATED,
  documents: [UPLOAD],
}
const CHILD = {
  ...FAILED,
  job_id: 'job-2',
  state: 'done',
  total: 1,
  processed: 1,
  retry_of: 'job-1',
  failures: [],
}

async function mockQueue(page: Page, onRetry: () => void): Promise<void> {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: EMPTY_DOCUMENTS }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: { sessions: [] } }))
  await page.route('**/jobs', (route) => route.fulfill({ json: { jobs: [FAILED] } }))
  await page.route('**/jobs/job-1/retry', (route) => {
    onRetry()
    return route.fulfill({ status: 202, json: CHILD })
  })
  await page.route('**/jobs/job-1', (route) => route.fulfill({ json: FAILED }))
  await page.route('**/jobs/job-2', (route) => route.fulfill({ json: CHILD }))
  await page.route('**/sources', (route) => route.fulfill({ json: EMPTY_SOURCES }))
  await page.route('**/info', (route) => route.fulfill({ json: INFO }))
}

test('a partial job retries its failed file as a new job', async ({ page }) => {
  let retried = false
  await mockQueue(page, () => {
    retried = true
  })
  await page.goto('/queue?job=job-1')

  await expect(page.getByRole('heading', { name: 'Загрузка: scan.pdf' })).toBeVisible()
  await expect(page.getByText('Не обработано: 1')).toBeVisible()
  // The plugin's exception text belongs to the log, not to the screen.
  await expect(page.getByText('OcrFailed: скан не распознан')).toHaveCount(0)

  await page.getByRole('button', { name: 'Повторить неудавшиеся' }).click()

  await expect(page).toHaveURL(/job=job-2/)
  await expect(page.getByRole('heading', { name: 'Загрузка: scan.pdf' })).toBeVisible()
  await expect(page.getByText('готово')).toBeVisible()
  expect(retried).toBe(true)
})

test('a job with only a general failure still offers a retry', async ({ page }) => {
  const failed = {
    ...FAILED,
    kind: 'corpus',
    targets: [],
    total: null,
    processed: 0,
    failures: [],
    documents: [],
    error: 'ConfigError: connector found no sources',
  }
  const child = { ...failed, job_id: 'job-2', state: 'queued', retry_of: 'job-1', error: null }
  await mockQueue(page, () => {})
  await page.route('**/jobs/job-1', (route) => route.fulfill({ json: failed }))
  await page.route('**/jobs/job-1/retry', (route) => route.fulfill({ status: 202, json: child }))
  await page.route('**/jobs/job-2', (route) => route.fulfill({ json: child }))
  await page.goto('/queue?job=job-1')

  await expect(page.getByRole('button', { name: 'Повторить' })).toBeVisible()
  // A failed job offers an action, not the connector's exception text.
  await expect(page.getByText('Не удалось обработать. Попробуйте ещё раз.')).toBeVisible()
  await expect(page.getByText(/connector found no sources/)).toHaveCount(0)
})
