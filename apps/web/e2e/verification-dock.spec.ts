import { expect, test } from './test'

import { routeInfo } from './fixtures/info'

/**
 * Two sources stay open together: the answer, the panel, and both passages stay reachable.
 * The panel names one source at a time and walks them with «Предыдущий/Следующий источник»;
 * walking is not closing, so both stay open until Escape or the sheet is dismissed.
 */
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
      body: [
        { kind: 'text', number: 0, text: 'Оплата - 30 дней ' },
        { kind: 'citation', number: 1, text: '' },
        { kind: 'text', number: 0, text: ', акт подписан ' },
        { kind: 'citation', number: 2, text: '' },
        { kind: 'text', number: 0, text: '.' },
      ],
      ts: '2026-11-01T08:00:01Z',
      citations: [
        {
          chunk_id: 'chunk-1',
          document_id: 'doc-1',
          page_from: 0,
          page_to: 0,
          snippet: 'Оплата в течение 30 дней.',
          source: 'upload:dogovor.pdf',
          document_title: 'Договор аренды',
          page_count: 1,
        },
        {
          chunk_id: 'chunk-2',
          document_id: 'doc-2',
          page_from: 0,
          page_to: 0,
          snippet: 'Акт подписан сторонами.',
          source: 'upload:akt.pdf',
          document_title: 'Акт приёма',
          page_count: 1,
        },
      ],
    },
  ],
  next_before: null,
}

function done(documentId: string, title: string, sourceName: string) {
  return {
    document_id: documentId,
    display_name: title,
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
  await page.route('**/jobs**', (route) => route.fulfill({ json: { jobs: [] } }))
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

test.beforeEach(async ({ page }) => {
  await routeInfo(page)
})

test('two sources are open at once and the page does not lock', async ({ page }) => {
  await page.goto('/chat/session-1?open=doc-1:0:0,doc-2:0:0&tab=doc-1:0:0')

  const dock = page.getByRole('complementary', { name: 'Проверка источников' })
  // One source at a time, named — and the panel counts the open ones, so the second is
  // open even while the first is being read.
  await expect(dock.getByRole('heading', { name: 'Договор аренды' })).toBeVisible()
  await expect(dock).toContainText('1 из 2')
  await expect(dock.getByRole('blockquote')).toContainText('Оплата в течение 30 дней.')

  await dock.getByRole('button', { name: 'Следующий источник' }).click()
  await expect(dock.getByRole('heading', { name: 'Акт приёма' })).toBeVisible()
  await expect(dock).toContainText('2 из 2')
  await expect(dock.getByRole('blockquote')).toContainText('Акт подписан сторонами.')
  await expect(dock.getByRole('blockquote')).not.toContainText('Оплата в течение 30 дней.')

  // Walking back is not reopening: both sources were open the whole time.
  await dock.getByRole('button', { name: 'Предыдущий источник' }).click()
  await expect(dock.getByRole('heading', { name: 'Договор аренды' })).toBeVisible()
  await expect(dock.getByRole('blockquote')).toContainText('Оплата в течение 30 дней.')
  await expect(dock.getByRole('button', { name: 'Закрыть все' })).toHaveCount(0)

  expect(await page.evaluate(() => document.body.style.overflow)).toBe('')
})

/**
 * The fragment is not previewed under the pointer any more — it lives in the panel. What
 * did not change: the quote is the one stored with the answer, so opening it costs no
 * request for the page it came from.
 */
test('a source row opens its quoted passage without a request', async ({ page }) => {
  let pageRequests = 0
  await page.route('**/documents/doc-1/pages**', (route) => {
    pageRequests += 1
    return route.fulfill({ json: pages('doc-1', 'Оплата в течение 30 календарных дней.') })
  })

  await page.goto('/chat/session-1')

  const source = page.getByRole('button', { name: /Договор аренды/ })
  await source.click()
  const dock = page.getByRole('complementary', { name: 'Проверка источников' })
  await expect(dock.getByRole('blockquote')).toContainText('Оплата в течение 30 дней.')
  expect(pageRequests).toBe(0)
})
