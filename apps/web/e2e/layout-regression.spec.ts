import { expect, test } from './test'
import type { Page } from '@playwright/test'

const ME = { kind: 'local', scopes: ['*'] }
const DOCUMENTS = {
  namespace: 'default',
  documents: [
    {
      document_id: 'doc-1',
      title: 'Справочник сотрудника',
      source_name: 'employee-guide.pdf',
      page_from: 0,
      page_to: 0,
      chunks: 20,
      origin: 'upload',
      title_source: 'ocr',
      attrs: {},
    },
  ],
  total: 1,
  next_after: null,
  // The list carries the counts the chips print; one uploaded document, no tags.
  facets: { origins: [{ origin: 'upload', count: 1 }], attrs: [] },
}
const CITATIONS = Array.from({ length: 20 }, (_, index) => ({
  chunk_id: `chunk-${String(index + 1).padStart(2, '0')}`,
  document_id: 'doc-1',
  page_from: 0,
  page_to: 0,
  snippet: `Фрагмент ${index + 1}`,
  source: 'upload:employee-guide.pdf',
  block_ids: [],
  // The claim and the name travel with the citation now: the dock shows them without
  // asking for the document, so a fixture without them would draw an empty panel.
  claim: `Ответ подтверждён источниками [chunk-${String(index + 1).padStart(2, '0')}].`,
  document_title: 'Памятка сотруднику',
  page_count: 1,
}))
const SESSION = {
  session: {
    session_id: 'session-long',
    namespace: 'default',
    title: 'Источники ответа',
    model: 'fixture',
    pipeline_hash: 'hash',
    started_at: '2026-11-01T08:00:00Z',
  },
  messages: [
    {
      seq: 1,
      role: 'user',
      text: 'Какие источники подтверждают ответ?',
      ts: '2026-11-01T08:00:00Z',
      citations: [],
    },
    {
      seq: 2,
      role: 'assistant',
      text: `Ответ подтверждён источниками ${CITATIONS.map((item) => `[${item.chunk_id}]`).join('')}.`,
      ts: '2026-11-01T08:00:01Z',
      citations: CITATIONS,
    },
  ],
  next_before: null,
}
const INDEX_SESSION = {
  session: {
    session_id: 'session-index',
    namespace: 'default',
    title: 'Вопросы по рабочим правилам',
    model: 'fixture',
    pipeline_hash: 'hash',
    started_at: '2026-11-05T08:15:00Z',
  },
  messages: [
    {
      seq: 1,
      role: 'user',
      text: 'Как согласовать отпуск?',
      ts: '2026-11-05T08:15:00Z',
      citations: [],
    },
    {
      seq: 2,
      role: 'assistant',
      // Three long exchanges earn an index; three short exchanges fit and do not.
      text: 'Подайте заявку через внутреннюю систему и дождитесь подтверждения руководителя. '.repeat(
        40,
      ),
      ts: '2026-11-05T08:15:12Z',
      citations: [],
    },
    {
      seq: 3,
      role: 'user',
      text: 'Если нужно изменить график работы, что делать?',
      ts: '2026-11-05T08:19:00Z',
      citations: [],
    },
    {
      seq: 4,
      role: 'assistant',
      text: 'Согласуйте изменение с руководителем, затем проверьте обновлённый график.',
      ts: '2026-11-05T08:19:10Z',
      citations: [],
    },
    {
      seq: 5,
      role: 'user',
      text: 'Где найти актуальную версию справочника сотрудников?',
      ts: '2026-11-05T08:23:00Z',
      citations: [],
    },
    {
      seq: 6,
      role: 'assistant',
      text: 'Откройте раздел «Документы» и выберите файл с последней датой обновления.',
      ts: '2026-11-05T08:23:08Z',
      citations: [],
    },
  ],
  next_before: null,
}

async function routeWorkspace(page: Page) {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: { jobs: [] } }))
  await page.route('**/sources**', (route) =>
    route.fulfill({ json: { namespace: 'default', sources: [], connector: '', location: '' } }),
  )
  await page.route('**/info', (route) =>
    route.fulfill({
      json: {
        namespace: 'default',
        corpus: 'default',
        corpus_version: '1',
        index_hash: 'hash',
        pipeline_hash: 'hash',
        stages: [],
      },
    }),
  )
  await page.route('**/sessions**', (route) => {
    const { pathname } = new URL(route.request().url())
    return route.fulfill({
      json:
        pathname === '/v1/sessions/session-long'
          ? SESSION
          : pathname === '/v1/sessions/session-index'
            ? INDEX_SESSION
            : { sessions: [] },
    })
  })
}

test('the corpus search keeps a useful width on a 320px screen', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 })
  await routeWorkspace(page)
  // The order is offered only where there is something to order (ADR-0095), so the row
  // this test measures needs a second document. Registered last, it answers first.
  const [first] = DOCUMENTS.documents
  await page.route('**/documents**', (route) =>
    route.fulfill({
      json: {
        ...DOCUMENTS,
        documents: [first, { ...first, document_id: 'doc-2', title: 'Памятка по отпускам' }],
        total: 2,
        facets: { origins: [{ origin: 'upload', count: 2 }], attrs: [] },
      },
    }),
  )
  await page.goto('/corpus')

  const search = page.getByRole('searchbox', { name: 'Найти документ' })
  const sort = page.getByRole('combobox', { name: 'Сортировка' })
  const searchBox = await search.boundingBox()
  const sortBox = await sort.boundingBox()

  expect(searchBox?.width).toBeGreaterThanOrEqual(250)
  expect(sortBox?.y).toBeGreaterThan(searchBox?.y ?? 0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
})

test('a long run of source markers wraps without horizontal page overflow', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 760 })
  await routeWorkspace(page)
  await page.goto('/chat/session-long')

  const run = page.locator('.cite-run')
  await expect(run).toContainText('20')
  const metrics = await run.evaluate((element) => {
    const fragments = Array.from(element.getClientRects())
    const items = Array.from(element.querySelectorAll('.cite-item'))
    return {
      fragmentCount: fragments.length,
      right: Math.max(...fragments.map((rect) => rect.right)),
      itemRights: items.map((item) => item.getBoundingClientRect().right),
    }
  })

  expect(metrics.fragmentCount).toBeGreaterThan(1)
  expect(metrics.right).toBeLessThanOrEqual(320)
  expect(metrics.itemRights.every((right) => right <= 320)).toBe(true)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
})

test('desktop question numbers align with the first line of each question', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1200 })
  await routeWorkspace(page)
  await page.goto('/chat/session-index')

  const index = page.getByRole('navigation', { name: 'Вопросы диалога' })
  const rows = index.locator('li')
  await expect(rows).toHaveCount(3)
  const offsets = await rows.evaluateAll((items) =>
    items.map((item) => {
      const number = item.querySelector('div > span')
      const firstLine = item.querySelector('a > span')
      if (!number || !firstLine)
        throw new Error('Question index row is missing its number or label')
      return Math.abs(number.getBoundingClientRect().top - firstLine.getBoundingClientRect().top)
    }),
  )

  expect(offsets.every((offset) => offset <= 1)).toBe(true)
})

test('the palette hint appears without moving the control beside it', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await routeWorkspace(page)
  await page.goto('/')

  const palette = page.getByRole('button', { name: 'Перейти' })
  const menu = page.getByRole('button', { name: 'Ещё' })
  const target = await palette.boundingBox()
  const neighbour = await menu.boundingBox()

  await palette.hover()
  // The hint was drawn inside this button, so hovering grew it by forty pixels and the
  // menu on its right slid out from under the pointer on the way to it.
  await expect(page.locator('header kbd')).toBeVisible()

  expect(await palette.boundingBox()).toEqual(target)
  expect(await menu.boundingBox()).toEqual(neighbour)
})
