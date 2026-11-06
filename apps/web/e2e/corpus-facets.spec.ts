import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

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
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: JOBS }))
  await page.route('**/sessions/*', (route) => route.fulfill({ json: SESSION_DETAIL }))
}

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
  expect(asked).toMatchObject({ query: 'сроки оплаты', document_ids: ['doc-1'] })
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

test('a name and a tag are saved one document at a time', async ({ page }) => {
  const patches: { documentId: string; body: Record<string, unknown> }[] = []
  await fixtures(page)
  await page.route('**/documents/**', async (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback()
    const documentId = new URL(route.request().url()).pathname.split('/').pop() ?? ''
    const body = route.request().postDataJSON() as Record<string, unknown>
    patches.push({ documentId, body })
    await route.fulfill({ json: { ...DOCUMENTS.documents[0], ...body } })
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

  await expect.poll(() => patches.length).toBe(2)
  expect(patches[1]).toEqual({
    documentId: 'doc-1',
    body: { attrs: { collection: '2026' } },
  })
})
