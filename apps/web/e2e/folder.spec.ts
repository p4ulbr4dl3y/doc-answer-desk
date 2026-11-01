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

  await expect(page.getByRole('heading', { name: 'Папка с документами' })).toBeVisible()
  await expect(page.getByText('Все файлы из папки уже в корпусе.')).toBeVisible()
  await expect(page.getByText('Показать уже добавленные')).toHaveCount(0)

  await page.getByRole('button', { name: 'Проверить папку' }).click()

  await expect(page.getByText('В папке нет изменений.')).toBeVisible()
  await expect(page.getByText(/проверено/)).toBeVisible()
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
  await page.goto('/queue')

  await expect(page.getByRole('checkbox', { name: 'new.md, новый' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Добавить (1)' })).toBeVisible()
  await expect(page.getByText('Все файлы из папки уже в корпусе.')).toHaveCount(0)
  await expect(page.getByText('Показать уже добавленные')).toHaveCount(0)
})
