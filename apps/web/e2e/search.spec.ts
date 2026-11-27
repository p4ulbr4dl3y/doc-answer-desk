import { expect, test } from './test'

import { routeInfo } from './fixtures/info'

import { routeAnswer } from './sse'

/** Retrieval hands its question and its documents over to the chat, which asks `/ask`. */
const ME = { kind: 'local', scopes: ['*'] }
const DOCUMENTS = {
  namespace: 'default',
  documents: [
    {
      document_id: 'doc-1',
      display_name: 'Договор поставки',
      title: 'Договор поставки',
      source_name: 'dogovor.pdf',
      page_from: 0,
      page_to: 4,
      total_pages: 5,
      chunks: 7,
      origin: 'upload',
      title_source: 'ocr',
      attrs: {},
    },
    {
      document_id: 'doc-2',
      display_name: 'Акт приёма',
      title: 'Акт приёма',
      source_name: 'akt.pdf',
      page_from: 0,
      page_to: 1,
      total_pages: 2,
      chunks: 2,
      origin: 'upload',
      title_source: 'ocr',
      attrs: {},
    },
  ],
  total: 2,
  next_after: null,
}
const SESSIONS = { sessions: [] }
const JOBS = { jobs: [] }
const HITS = {
  namespace: 'default',
  hits: [
    {
      chunk_id: 'chunk-1',
      document_id: 'doc-1',
      page_from: 1,
      page_to: 1,
      score: 0.71234,
      matched: true,
      score_kind: 'cosine',
      source: 'upload:dogovor.pdf',
      file_label: 'dogovor.pdf',
      text: 'Оплата в течение 30 календарных дней.',
      snippet_plain: 'Оплата в течение 30 календарных дней.',
      highlight_terms: ['оплата'],
    },
    {
      chunk_id: 'chunk-2',
      document_id: 'doc-2',
      page_from: 0,
      page_to: 0,
      score: 0.0412,
      matched: false,
      score_kind: 'rrf',
      source: 'upload:akt.pdf',
      file_label: 'akt.pdf',
      text: 'Акт подписан сторонами.',
      snippet_plain: 'Акт подписан сторонами.',
      highlight_terms: ['оплата'],
    },
  ],
}
const SESSION_DETAIL = {
  session: {
    session_id: 'session-1',
    namespace: 'default',
    title: 'Оплата',
    model: 'fake',
    pipeline_hash: 'hash',
    started_at: '2026-11-01T08:00:00Z',
  },
  messages: [
    {
      seq: 1,
      role: 'user',
      text: 'сроки оплаты',
      ts: '2026-11-01T08:00:00Z',
      citations: [],
    },
    {
      seq: 2,
      role: 'assistant',
      text: 'Оплата - 30 календарных дней.',
      ts: '2026-11-01T08:00:01Z',
      citations: [],
    },
  ],
  next_before: null,
}

test.beforeEach(async ({ page }) => {
  await routeInfo(page)
})

test('a search reaches the chat with its question and document filter', async ({ page }) => {
  let asked: unknown
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route(/\/v1\/documents(\?.*)?$/, (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/documents/*/pages*', (route) => {
    const id = route
      .request()
      .url()
      .match(/\/documents\/([^/?]+)\/pages/)?.[1]
    const doc = DOCUMENTS.documents.find((d) => d.document_id === id)
    return route.fulfill({
      json: {
        namespace: 'default',
        document_id: id,
        source: doc?.source_name ? `upload:${doc.source_name}` : '',
        source_name: doc?.source_name ?? '',
        content_hash: 'a'.repeat(64),
        media_type: 'application/pdf',
        display_name: doc?.display_name ?? doc?.title ?? '',
        title: doc?.title ?? '',
        title_source: 'ocr',
        heading: '',
        origin: 'upload',
        page_count: 1,
        pages: [],
      },
    })
  })
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: JOBS }))
  await page.route('**/search', (route) => route.fulfill({ json: HITS }))
  await routeAnswer(page, { text: 'Оплата - 30 календарных дней.' }, (body) => {
    asked = body
  })
  await page.route('**/sessions/*', (route) => route.fulfill({ json: SESSION_DETAIL }))

  await page.goto('/search?q=сроки+оплаты&k=10')

  await expect(page.getByText('Оплата в течение 30 календарных дней.')).toBeVisible()
  // The hit names the document, never the plugin that produced it.
  await expect(page.getByText('Договор поставки')).toBeVisible()
  await expect(page.getByText('upload:dogovor.pdf')).toHaveCount(0)
  // Retrieval knobs are not a reader's choice: there is no settings button to open.
  await expect(page.getByRole('button', { name: 'Настройки' })).toHaveCount(0)

  // The offer is an address, not a control: it carries the query and the documents it
  // found, so the chat it opens can be linked to.
  await page.getByRole('link', { name: 'Спросить по этим документам' }).click()
  await expect(page).toHaveURL(/[?&]docs=doc-1(,|%2C)doc-2/)
  // The chat states the scope on the composer itself: one removable chip per document.
  const scope = page.getByRole('list', { name: 'Вопрос по документам' })
  await expect(scope.getByRole('listitem')).toHaveCount(2)
  await expect(scope.getByRole('button', { name: 'Убрать Договор поставки' })).toBeVisible()
  await expect(scope.getByRole('button', { name: 'Убрать Акт приёма' })).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Вопрос' })).toHaveValue('сроки оплаты')

  await page.getByRole('button', { name: 'Спросить', exact: true }).click()

  await expect(page).toHaveURL(/\/chat\//)
  await expect(page.getByText('Оплата - 30 календарных дней.')).toBeVisible()
  expect(asked).toMatchObject({
    query: 'сроки оплаты',
    document_ids: ['doc-1', 'doc-2'],
    k: 10,
  })
})

test('the server match flag decides the result group', async ({ page }) => {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: JOBS }))
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/search', (route) =>
    route.fulfill({
      json: {
        namespace: 'default',
        hits: [
          {
            ...HITS.hits[0],
            text: 'Оплата',
            text_plain: 'Оплата',
            snippet: 'Оплата',
            snippet_plain: 'Оплата',
            matched: false,
          },
        ],
      },
    }),
  )
  await page.goto('/search?q=оплата')
  await expect(page.getByText('В найденных местах нет слов запроса').last()).toBeVisible()
  await page.getByRole('button', { name: 'Показать ближайшее по смыслу (1)' }).click()
  await expect(page.getByText('Оплата', { exact: true })).toBeVisible()
  // A near-miss lacks exact word matches, so SearchHitRow deliberately omits <mark>.
  await expect(page.locator('mark')).toHaveCount(0)
})
