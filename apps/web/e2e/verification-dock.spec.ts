import { expect, test } from '@playwright/test'

/** Two sources stay open together: the answer and both passages are on screen at once. */
const ME = { kind: 'local', scopes: ['*'] }
const DOCUMENTS = {
  namespace: 'default',
  documents: [
    done('doc-1', 'Договор аренды', 'dogovor.pdf'),
    done('doc-2', 'Акт приёма', 'akt.pdf'),
  ],
  total: 2,
  next_after: null,
}
const SESSIONS = { sessions: [] }
const SESSION = {
  session: {
    session_id: 'session-1',
    namespace: 'default',
    title: 'Оплата',
    model: 'fake',
    pipeline_hash: 'hash',
    started_at: '2026-11-01T08:00:00Z',
  },
  messages: [
    { seq: 1, role: 'user', text: 'сроки оплаты', ts: '2026-11-01T08:00:00Z', citations: [] },
    {
      seq: 2,
      role: 'assistant',
      text: 'Оплата - 30 дней [1], акт подписан [2].',
      ts: '2026-11-01T08:00:01Z',
      citations: [
        {
          chunk_id: 'chunk-1',
          document_id: 'doc-1',
          page_from: 0,
          page_to: 0,
          snippet: 'Оплата в течение 30 дней.',
          source: 'upload:dogovor.pdf',
        },
        {
          chunk_id: 'chunk-2',
          document_id: 'doc-2',
          page_from: 0,
          page_to: 0,
          snippet: 'Акт подписан сторонами.',
          source: 'upload:akt.pdf',
        },
      ],
    },
  ],
  next_before: null,
}

function done(documentId: string, title: string, sourceName: string) {
  return {
    document_id: documentId,
    title,
    source_name: sourceName,
    page_from: 0,
    page_to: 1,
    chunks: 3,
    origin: 'upload',
    title_source: 'ocr',
  }
}

function pages(documentId: string, text: string) {
  return {
    namespace: 'default',
    document_id: documentId,
    heading: '',
    page_count: 1,
    pages: [
      {
        index: 0,
        width: 0,
        height: 0,
        blocks: [{ block_id: 'b1', type: 'text', text, tables: [] }],
      },
    ],
    source: '',
    content_hash: '',
    media_type: '',
    origin: 'upload',
  }
}

test.beforeEach(async ({ page }) => {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/documents/doc-1/pages**', (route) =>
    route.fulfill({ json: pages('doc-1', 'Оплата в течение 30 календарных дней.') }),
  )
  await page.route('**/documents/doc-2/pages**', (route) =>
    route.fulfill({ json: pages('doc-2', 'Акт подписан сторонами.') }),
  )
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/sessions/*', (route) => route.fulfill({ json: SESSION }))
})

test('two sources are open at once and the page does not lock', async ({ page }) => {
  await page.goto('/chat/session-1?open=doc-1:0:0,doc-2:0:0&tab=doc-1:0:0')

  const dock = page.getByRole('complementary', { name: 'Проверка источников' })
  const tabs = dock.getByRole('tablist', { name: 'Открытые источники' })
  await expect(tabs.getByRole('tab', { name: 'Договор аренды' })).toBeVisible()
  await expect(tabs.getByRole('tab', { name: 'Акт приёма' })).toBeVisible()
  await expect(dock.getByRole('blockquote')).toContainText('Оплата в течение 30 дней.')

  await tabs.getByRole('tab', { name: 'Акт приёма' }).click()
  await expect(dock.getByRole('blockquote')).toContainText('Акт подписан сторонами.')
  await expect(dock.getByRole('blockquote')).not.toContainText('Оплата в течение 30 дней.')

  expect(await page.evaluate(() => document.body.style.overflow)).toBe('')
})

test('hovering a source shows the quoted passage without a request', async ({ page }) => {
  let pageRequests = 0
  await page.route('**/documents/doc-1/pages**', (route) => {
    pageRequests += 1
    return route.fulfill({ json: pages('doc-1', 'Оплата в течение 30 календарных дней.') })
  })

  await page.goto('/chat/session-1')

  const source = page.getByRole('button', { name: /Договор аренды/ })
  await source.hover()
  await expect(page.getByText('Оплата в течение 30 дней.')).toBeVisible()
  expect(pageRequests).toBe(0)
})
