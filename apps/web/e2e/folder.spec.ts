import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

/** The folder is a scan, not a second corpus screen: settled files become one sentence. */
const ME = { kind: 'local', scopes: ['*'] }
const EMPTY_DOCUMENTS = { namespace: 'default', documents: [], total: 0, next_after: null }
const EMPTY_JOBS = { jobs: [] }
const INFO = {
  namespace: 'default',
  corpus: 'default',
  corpus_version: '1',
  index_hash: 'hash',
  pipeline_hash: 'hash',
  stages: [],
}
const INDEXED_SOURCE = {
  uri: 'file:///docs/arenda.md',
  document_id: 'doc-1',
  title: 'arenda.md',
  pages: 2,
  chunks: 3,
  size: 100,
}
const INDEXED = {
  namespace: 'default',
  connector: 'folder',
  location: '/docs',
  sources: [INDEXED_SOURCE],
}
const NEW_JOB = {
  job_id: 'job-new',
  state: 'queued',
  kind: 'sources',
  targets: ['file:///docs/new.md'],
  current: '',
  stage: '',
  total: 1,
  processed: 0,
  error: null,
  retry_of: '',
  failures: [],
  created_at: '2026-11-01T08:00:00Z',
  started_at: null,
  finished_at: null,
  documents: [],
}
const SCAN = {
  namespace: 'default',
  scanned_at: '2026-11-01T08:00:00Z',
  added: [],
  changed: [],
  missing: [],
  unchanged: [
    {
      uri: INDEXED_SOURCE.uri,
      document_id: INDEXED_SOURCE.document_id,
      state: 'unchanged',
    },
  ],
}

async function mockQueue(page: Page, sources: typeof INDEXED): Promise<void> {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: EMPTY_DOCUMENTS }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: { sessions: [] } }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: EMPTY_JOBS }))
  await page.route('**/sources', (route) => route.fulfill({ json: sources }))
  await page.route('**/sources/scan', (route) => route.fulfill({ json: SCAN }))
  await page.route('**/info', (route) => route.fulfill({ json: INFO }))
}

test('settled folder files are a sentence, not a second list', async ({ page }) => {
  await mockQueue(page, INDEXED)
  await page.goto('/queue')

  // The folder is a line under the queue's own heading, not a screen of its own.
  await expect(page.getByRole('heading', { name: 'Загрузка документов' })).toBeVisible()
  await expect(page.getByText('Все файлы из папки уже добавлены')).toBeVisible()
  await expect(page.getByText('Показать уже добавленные')).toHaveCount(0)

  // The comparison is the quiet move of the line, and its own verb.
  await page.getByRole('button', { name: 'Найти изменения' }).click()

  await expect(page.getByText('В папке нет изменений')).toBeVisible()
  await expect(page.getByText(/сверено/)).toBeVisible()
})

test('a file that is not indexed yet is the only row with a choice', async ({ page }) => {
  await mockQueue(page, {
    ...INDEXED,
    sources: [
      INDEXED_SOURCE,
      {
        uri: 'file:///docs/new.md',
        document_id: '',
        title: 'new.md',
        pages: 0,
        chunks: 0,
        size: 50,
      },
    ],
  })
  await page.route('**/ingest', (route) =>
    route.fulfill({ status: 202, json: { job_id: 'job-new' } }),
  )
  await page.route('**/jobs/job-new', (route) => route.fulfill({ json: NEW_JOB }))
  await page.goto('/queue')

  // One file is the offer: the address the index already answers for is not counted, and a
  // single choice needs no list of checkboxes to be made in.
  await expect(page.getByText('В папке 1 файл к добавлению')).toBeVisible()
  await expect(page.getByRole('checkbox')).toHaveCount(0)
  await expect(page.getByText('Все файлы из папки уже добавлены')).toHaveCount(0)
  await expect(page.getByText('Показать уже добавленные')).toHaveCount(0)

  // The one choice is that file and no other: the request carries only its address.
  const sent = page.waitForRequest('**/ingest')
  await page.getByRole('button', { name: 'Добавить файл', exact: true }).click()
  expect((await sent).postDataJSON()).toEqual({
    paths: [],
    sources: ['file:///docs/new.md'],
  })
})
