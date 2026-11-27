import { expect, test } from './test'
import type { Page } from '@playwright/test'

import { refuse } from './fixtures/errors'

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
  // The queue follows its jobs over SSE; an empty stream keeps the list on the poll.
  await page.route('**/jobs/stream', (route) =>
    route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' }),
  )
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

  // The entry is the page's heading for this job: it names the file and stands open.
  await expect(page.getByRole('heading', { name: 'Загрузка документов' })).toBeVisible()
  await expect(page.getByRole('button', { expanded: true })).toContainText('scan.pdf')
  // One file, one verdict: the badge says the job came through only in part.
  await expect(page.getByText('частично')).toBeVisible()
  // The plugin's exception text belongs to the log, not to the screen.
  await expect(page.getByText('OcrFailed: скан не распознан')).toHaveCount(0)

  await page.getByRole('button', { name: 'Повторить' }).click()

  await expect(page).toHaveURL(/job=job-2/)
  await expect(page.getByRole('button', { expanded: true })).toContainText('scan.pdf')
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
  // The screen reads the queue, not one id: an entry only the id route knows never renders.
  await page.route('**/jobs', (route) => route.fulfill({ json: { jobs: [failed] } }))
  await page.route('**/jobs/job-1', (route) => route.fulfill({ json: failed }))
  await page.route('**/jobs/job-1/retry', (route) => route.fulfill({ status: 202, json: child }))
  await page.route('**/jobs/job-2', (route) => route.fulfill({ json: child }))
  await page.goto('/queue?job=job-1')

  await expect(page.getByRole('button', { name: 'Повторить' })).toBeVisible()
  // A failed job offers an action, and the cause in the reader's words first.
  await expect(page.getByText('Не удалось обработать. Попробуйте ещё раз.')).toBeVisible()
  await expect(page.getByText('причина')).toBeVisible()
  // The connector's line is the second account, not the verdict: it stays under the
  // sentence only because an unmapped class leaves the sentence with nothing more to say.
  await expect(page.getByText('ConfigError: connector found no sources')).toBeVisible()
})

/**
 * A job that finished while the reader was looking at it.
 *
 * The retry button was drawn from the row the queue had a moment ago; by the time it is
 * pressed the job is done, and the service says so with `JobConflict` — not with a bare
 * 409, which the screen would read as a lost race between two retries and answer with
 * «Повтор уже запущен».
 */
test('a job that finished before the retry says so, instead of offering the retry again', async ({
  page,
}) => {
  const done = { ...FAILED, state: 'done', failures: [], error: null }
  await mockQueue(page, () => {})
  // A running row, so the screen draws the retry the reader is about to press.
  let call = 0
  await page.route('**/jobs', (route) => {
    call++
    return route.fulfill({ json: { jobs: [call === 1 ? FAILED : done] } })
  })
  await page.route('**/jobs/job-1', (route) => route.fulfill({ json: FAILED }))
  await page.route('**/jobs/job-1/retry', refuse(409, 'JobConflict', 'job job-1 is done'))
  await page.goto('/queue?job=job-1')

  await page.getByRole('button', { name: 'Повторить' }).click()

  await expect(page.getByText('Не удалось повторить')).toBeVisible()
  // The typed code, not the transport's: «уже неактуально» is the sentence for a job that
  // moved on, and a screen that only knew the status would print the generic line.
  await expect(page.getByText('Действие уже неактуально — обновите страницу.')).toBeVisible()
  await expect(page.getByText('Повтор уже запущен. Обновите очередь.')).toHaveCount(0)
  // The service's own words stay in the log, not on the screen.
  await expect(page.getByText('job job-1 is done')).toHaveCount(0)
})
