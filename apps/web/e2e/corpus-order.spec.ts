import { expect, test } from './test'

import type { Page } from '@playwright/test'

import { listResponse } from './fixtures/corpus-list'
import type { CorpusRow } from './fixtures/corpus-list'
import { routeInfo } from './fixtures/info'

/**
 * The order of the corpus list (ADR-0095): newest first unless the link says otherwise, the
 * day a row arrived printed only under that order, and a rename that leaves the row where
 * the reader's hand is.
 *
 * The list is answered by the double of the server's sort, and a rename writes to the rows
 * that double reads - so a row that stays put stays because the order does not depend on
 * the name, not because the fixture never re-sorted.
 */
const NOW = new Date('2026-11-06T09:40:00.000Z')
const ME = { kind: 'local', scopes: ['*'] }

// One zone for the calendar days below, wherever the suite runs.
test.use({ timezoneId: 'Europe/Moscow' })

function row(id: string, title: string, added_at: string | null, pages = 3): CorpusRow {
  return {
    document_id: id,
    title,
    display_name: title,
    source_name: `${id}.pdf`,
    page_from: 0,
    page_to: pages - 1,
    chunks: pages * 2,
    origin: 'upload',
    title_source: 'ocr',
    attrs: {},
    added_at,
  }
}

/** Ids run against both orders, so neither can pass by being the fixture's own order. */
function corpus(): CorpusRow[] {
  return [
    row('doc-1', 'Положение об отпусках', '2026-11-03T08:00:00Z'),
    row('doc-2', 'Акт сверки', '2026-11-06T06:15:00Z'),
    row('doc-3', 'Договор аренды', '2026-11-05T14:20:00Z', 12),
    row('doc-4', 'Устав', '2025-09-01T09:00:00Z'),
  ]
}

/** Serve `rows` as the server would, and record the `sort` of every list request. */
async function serve(page: Page, rows: CorpusRow[]): Promise<string[]> {
  const sorts: string[] = []
  await page.clock.setFixedTime(NOW)
  await routeInfo(page)
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: { sessions: [] } }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: { jobs: [] } }))
  await page.route('**/documents**', (route) => {
    const url = new URL(route.request().url())
    sorts.push(url.searchParams.get('sort') ?? '')
    return route.fulfill({ json: listResponse(rows, url) })
  })
  // A rename is a write the next listing must show: the row is changed in place, the way
  // the store keeps `added_at` while the name changes.
  await page.route('**/documents/*', async (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback()
    const id = new URL(route.request().url()).pathname.split('/').pop() ?? ''
    const { title } = route.request().postDataJSON() as { title: string }
    const target = rows.find((candidate) => candidate.document_id === id)
    if (!target) return route.fulfill({ status: 404, json: {} })
    Object.assign(target, { title, display_name: title, title_source: 'uploader' })
    await route.fulfill({ json: target })
  })
  return sorts
}

/** The document names in the order the list prints them. */
function names(page: Page) {
  return page.getByRole('main').getByRole('listitem').getByRole('link')
}

async function rename(page: Page, from: string, to: string) {
  const item = page.getByRole('listitem').filter({ hasText: from })
  await item.getByRole('button', { name: 'Переименовать' }).click()
  await item.getByRole('textbox', { name: 'Новое название' }).fill(to)
  await item.getByRole('button', { name: 'Сохранить' }).click()
  await expect(page.getByRole('link', { name: to })).toBeVisible()
}

test('the corpus opens newest first and prints the day each document arrived', async ({ page }) => {
  const sorts = await serve(page, corpus())
  await page.goto('/corpus')

  await expect(names(page)).toHaveText([
    'Акт сверки',
    'Договор аренды',
    'Положение об отпусках',
    'Устав',
  ])
  expect(new Set(sorts)).toEqual(new Set(['added']))
  // The default is the absence of a choice: the address does not name it.
  await expect(page).not.toHaveURL(/sort=/)

  const item = (name: string) => page.getByRole('listitem').filter({ hasText: name })
  await expect(item('Акт сверки')).toContainText('стр. 1–3 · добавлен сегодня')
  await expect(item('Договор аренды')).toContainText('стр. 1–12 · добавлен вчера')
  await expect(item('Положение об отпусках')).toContainText('стр. 1–3 · добавлен 3 ноября')
  // Another year is said, or "1 сентября" would read as this autumn.
  await expect(item('Устав')).toContainText('стр. 1–3 · добавлен 1 сентября 2025 г.')
})

test('reading by name is a choice the address keeps, and it drops the dates', async ({ page }) => {
  await serve(page, corpus())
  await page.goto('/corpus')
  await expect(names(page).first()).toHaveText('Акт сверки')

  const sort = page.getByRole('combobox', { name: 'Сортировка' })
  await expect(sort).toHaveText('Сначала новые')
  await sort.click()
  // Two orders, each named by what stands first; the page-count order is not offered.
  await expect(page.getByRole('option')).toHaveText(['Сначала новые', 'По названию'])
  await page.getByRole('option', { name: 'По названию' }).click()

  await expect(page).toHaveURL(/[?&]sort=title\b/)
  await expect(names(page)).toHaveText([
    'Акт сверки',
    'Договор аренды',
    'Положение об отпусках',
    'Устав',
  ])
  const list = page.getByRole('main').getByRole('list')
  await expect(list).toContainText('стр. 1–12')
  await expect(list).not.toContainText('добавлен')

  await page.reload()
  await expect(sort).toHaveText('По названию')

  await sort.click()
  await page.getByRole('option', { name: 'Сначала новые' }).click()
  await expect(page).not.toHaveURL(/sort=/)
  await expect(page.getByRole('listitem').filter({ hasText: 'Устав' })).toContainText('2025')
})

test('a renamed document stays under the hand that renamed it', async ({ page }) => {
  await serve(page, corpus())
  await page.goto('/corpus')
  await expect(names(page)).toHaveCount(4)

  // From the top of the alphabet to its end: under an order by name this row would leave
  // the screen in a long list, and the reader would have to look for what they just named.
  await rename(page, 'Договор аренды', 'Яблоневый сад, аренда')

  await expect(names(page)).toHaveText([
    'Акт сверки',
    'Яблоневый сад, аренда',
    'Положение об отпусках',
    'Устав',
  ])
  // The name is new, the arrival is not.
  await expect(page.getByRole('listitem').filter({ hasText: 'Яблоневый сад' })).toContainText(
    'вчера',
  )
})

test('under the order by name a rename moves the row, as that order promises', async ({ page }) => {
  // The contrast that makes the test above mean something: the same write, the same
  // refetch, and the row does move when the name is the key.
  await serve(page, corpus())
  await page.goto('/corpus?sort=title')
  await expect(names(page).nth(1)).toHaveText('Договор аренды')

  await rename(page, 'Договор аренды', 'Яблоневый сад, аренда')

  await expect(names(page)).toHaveText([
    'Акт сверки',
    'Положение об отпусках',
    'Устав',
    'Яблоневый сад, аренда',
  ])
})

test('an old link to the page-count order opens the list newest first', async ({ page }) => {
  // The order is no longer offered; a saved link must still open a working screen.
  const sorts = await serve(page, corpus())
  await page.goto('/corpus?sort=pages')

  await expect(names(page).first()).toHaveText('Акт сверки')
  await expect(page.getByRole('combobox', { name: 'Сортировка' })).toHaveText('Сначала новые')
  expect(new Set(sorts)).toEqual(new Set(['added']))
  // The address stops naming an order the screen cannot show as chosen.
  await expect(page).not.toHaveURL(/sort=/)
})

test('documents indexed before arrivals were kept read by name, without a date', async ({
  page,
}) => {
  // An index built before store@10 has one date for everything or none at all: such rows
  // are one group, and inside a group the name decides.
  await serve(page, [
    row('doc-1', 'Устав', null),
    row('doc-2', 'Акт сверки', null),
    row('doc-3', 'Новый договор', '2026-11-06T06:15:00Z'),
  ])
  await page.goto('/corpus')

  await expect(names(page)).toHaveText(['Новый договор', 'Акт сверки', 'Устав'])
  await expect(page.getByRole('listitem').filter({ hasText: 'Новый договор' })).toContainText(
    'добавлен сегодня',
  )
  // No date is no label: a guessed day would be a fact nobody confirmed.
  const undated = page.getByRole('listitem').filter({ hasText: 'Устав' })
  await expect(undated).toContainText('стр. 1–3')
  await expect(undated).not.toContainText('добавлен')
})

test('a corpus of one document offers no order', async ({ page }) => {
  await serve(page, [row('doc-1', 'Устав', '2026-11-05T14:20:00Z')])
  await page.goto('/corpus')

  await expect(names(page)).toHaveText(['Устав'])
  await expect(page.getByRole('searchbox', { name: 'Найти документ' })).toBeVisible()
  await expect(page.getByRole('combobox', { name: 'Сортировка' })).toHaveCount(0)
})
