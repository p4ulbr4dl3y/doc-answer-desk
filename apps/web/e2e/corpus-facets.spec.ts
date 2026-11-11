import { expect, test } from './test'

import { routeInfo } from './fixtures/info'
import type { Page } from '@playwright/test'

import { listResponse } from './fixtures/corpus-list'
import { routeAnswer } from './sse'

/** A tag narrows the corpus, and the question that follows asks only about what is left. */
const ME = { kind: 'local', scopes: ['*'] }
const DOCUMENTS = {
  namespace: 'default',
  documents: [
    {
      document_id: 'doc-1',
      title: 'Договор аренды',
      source_name: 'dogovor.pdf',
      page_from: 0,
      page_to: 4,
      chunks: 7,
      origin: 'upload',
      title_source: 'ocr',
      attrs: { collection: '2026' },
    },
    {
      document_id: 'doc-2',
      title: 'Акт приёма',
      source_name: 'akt.pdf',
      page_from: 0,
      page_to: 1,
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
const SESSION_DETAIL = {
  session: {
    session_id: 'session-1',
    namespace: 'default',
    title: 'сроки оплаты',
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

async function fixtures(page: Page) {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  // The corpus list is answered by a double of the server's filter and facets: a static
  // payload would let a chip "work" by hiding rows the browser already had (ADR-0065).
  await page.route('**/documents**', (route) =>
    route.fulfill({ json: listResponse(DOCUMENTS.documents, new URL(route.request().url())) }),
  )
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: JOBS }))
  await page.route('**/sessions/*', (route) => route.fulfill({ json: SESSION_DETAIL }))
}

test.beforeEach(async ({ page }) => {
  await routeInfo(page)
})

test('a tag narrows the corpus and the question asks only about the tagged document', async ({
  page,
}) => {
  let asked: unknown
  await fixtures(page)
  await routeAnswer(page, { text: 'Оплата - 30 дней.' }, (body) => {
    asked = body
  })

  await page.goto('/corpus')
  await expect(page.getByRole('link', { name: 'Акт приёма' })).toBeVisible()

  const filters = page.getByRole('group', { name: 'Фильтры' })
  await filters.getByRole('button', { name: /Коллекция: 2026/ }).click()
  await expect(page).toHaveURL(/tags=collection(%3D|=)2026/)
  await expect(page.getByRole('link', { name: 'Договор аренды' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Акт приёма' })).toHaveCount(0)

  await page.getByRole('checkbox', { name: 'Выбрать все' }).check()
  await page.getByRole('button', { name: 'Спросить по выбранным' }).click()
  await expect(page).toHaveURL(/docs=doc-1/)
  // The chat screen loads on demand, so the corpus stays until its chunk arrives: wait
  // for the composer's scope list rather than for any text with the document name.
  await expect(
    page.getByRole('list', { name: 'Вопрос по документам' }).getByText('Договор аренды'),
  ).toBeVisible()

  await page.getByRole('textbox', { name: 'Вопрос' }).fill('сроки оплаты')
  await page.getByRole('button', { name: 'Спросить', exact: true }).click()

  await expect(page).toHaveURL(/\/chat\//)
  await expect.poll(() => asked).toMatchObject({ query: 'сроки оплаты', document_ids: ['doc-1'] })
})

test('on a phone the filters are a door with a count, not a wall of chips', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await fixtures(page)
  await page.goto('/corpus')

  const filters = page.getByRole('group', { name: 'Фильтры' })
  const chip = filters.getByRole('button', { name: /Коллекция: 2026/ })
  // Eleven chips stacked into eight rows pushed the list itself below the fold; the door
  // says how many filters are on, so a narrowed list never looks like a short one.
  await expect(chip).toBeHidden()
  await page.getByRole('button', { name: 'Фильтры', exact: true }).click()
  await expect(chip).toBeVisible()
  await chip.click()

  await expect(page.getByRole('link', { name: 'Акт приёма' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Фильтры · 1' })).toBeVisible()
})

test('the same tag twice clears the filter', async ({ page }) => {
  await fixtures(page)
  await page.goto('/corpus?tags=collection%3D2026')
  await expect(page.getByRole('link', { name: 'Акт приёма' })).toHaveCount(0)

  const filters = page.getByRole('group', { name: 'Фильтры' })
  await filters.getByRole('button', { name: /Коллекция: 2026/ }).click()

  await expect(page.getByRole('link', { name: 'Акт приёма' })).toBeVisible()
  await expect(page).not.toHaveURL(/tags=/)
})

test('a name is saved and a tag is queued as a batch', async ({ page }) => {
  // Navigation to the queue also loads its configured sources.
  await page.route('**/v1/sources', (route) =>
    route.fulfill({ json: { namespace: 'default', sources: [], connector: '', location: '' } }),
  )
  const patches: { documentId: string; body: Record<string, unknown> }[] = []
  await fixtures(page)
  await page.route('**/documents/**', async (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback()
    const documentId = new URL(route.request().url()).pathname.split('/').pop() ?? ''
    const body = route.request().postDataJSON() as Record<string, unknown>
    patches.push({ documentId, body })
    await route.fulfill({ json: { ...DOCUMENTS.documents[0], ...body } })
  })

  let batch: unknown
  await page.route('**/documents/batch', async (route) => {
    batch = route.request().postDataJSON()
    await route.fulfill({ status: 202, json: { job_id: 'batch-1', state: 'queued' } })
  })
  await page.goto('/corpus')
  const row = page.getByRole('listitem').filter({ hasText: 'Договор аренды' })

  await row.getByRole('button', { name: 'Переименовать' }).click()
  await row.getByRole('textbox', { name: 'Новое название' }).fill('Договор за 2026 год')
  await row.getByRole('button', { name: 'Сохранить' }).click()

  await expect.poll(() => patches.length).toBe(1)
  expect(patches[0]).toEqual({
    documentId: 'doc-1',
    body: { title: 'Договор за 2026 год' },
  })

  await row.getByRole('checkbox').check()
  // The tag form belongs to the selection bar, which sticks to the top of the list.
  await page.getByRole('button', { name: 'Теги', exact: true }).click()
  await page.getByRole('textbox', { name: 'Тег', exact: true }).fill('collection')
  await page.getByRole('textbox', { name: 'Значение' }).fill('2026')
  await page.getByRole('button', { name: 'Назначить', exact: true }).click()

  await expect(page).toHaveURL(/job=batch-1/)
  expect(patches).toHaveLength(1)
  expect(batch).toEqual({ action: 'tag', document_ids: ['doc-1'], attrs: { collection: '2026' } })
})

test('a tag on the second page is found, and the chip counts the whole corpus', async ({
  page,
}) => {
  // The defect ADR-0065 names: the screen used to narrow the page it had loaded, so a tag
  // that only the 55th document carries was unfindable while `total` counted everything.
  const rows = Array.from({ length: 55 }, (_, index) => ({
    document_id: `doc-${String(index + 1)}`,
    title: `Документ ${String(index + 1).padStart(2, '0')}`,
    source_name: `doc-${index + 1}.pdf`,
    page_from: 0,
    page_to: 1,
    chunks: 2,
    origin: 'upload',
    title_source: 'ocr',
    attrs: index === 54 ? { collection: '1974' } : {},
  }))
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) =>
    route.fulfill({ json: listResponse(rows, new URL(route.request().url())) }),
  )
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: JOBS }))

  // The address carries the page size, so the first page is 50 of 55 rows.
  await page.goto('/corpus?limit=50')
  // The tagged row is not on the page that is on screen.
  await expect(page.getByRole('link', { name: 'Документ 01', exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Документ 55', exact: true })).toHaveCount(0)

  const filters = page.getByRole('group', { name: 'Фильтры' })
  const chip = filters.getByRole('button', { name: /Коллекция: 1974/ })
  // The count is the server's: one document carries the tag, though none of them are here.
  await expect(chip).toContainText('1')

  await chip.click()
  await expect(page.getByRole('link', { name: 'Документ 55', exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Документ 01', exact: true })).toHaveCount(0)
  await expect(page.getByRole('heading', { level: 2 })).toHaveText('Найдено: 1 документ')
})

test('tagging 200 selected documents submits one batch job', async ({ page }) => {
  const documents = Array.from({ length: 200 }, (_, i) => ({
    document_id: `doc-${i}`,
    title: `Документ ${i}`,
    source_name: `${i}.pdf`,
    page_from: 0,
    page_to: 0,
    chunks: 1,
    origin: 'upload',
    title_source: 'ocr',
    attrs: {},
  }))
  let requests = 0
  let body: { document_ids: string[]; action: string } | undefined
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/sources**', (route) => route.fulfill({ json: { sources: [] } }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: JOBS }))
  await page.route('**/documents**', (route) =>
    route.fulfill({
      json: {
        namespace: 'default',
        documents,
        total: 200,
        next_after: null,
        facets: { origins: [], attrs: [] },
      },
    }),
  )
  await page.route('**/documents/batch', async (route) => {
    requests += 1
    body = route.request().postDataJSON()
    await route.fulfill({ status: 202, json: { job_id: 'batch-1', state: 'queued' } })
  })
  await page.goto('/corpus')
  await page.getByRole('checkbox', { name: 'Выбрать все на этой странице' }).check()
  await page.getByRole('button', { name: 'Теги' }).click()
  await page.getByLabel('Тег', { exact: true }).fill('year')
  await page.getByLabel('Значение').fill('2026')
  await page.getByRole('button', { name: 'Назначить' }).click()
  await expect(page).toHaveURL(/job=batch-1/)
  expect(requests).toBe(1)
  expect(body?.action).toBe('tag')
  expect(body?.document_ids).toHaveLength(200)
})
