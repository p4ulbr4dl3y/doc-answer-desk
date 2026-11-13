import { expect, test } from './test'

import { routeApi } from './fixtures/api'
import { DOCUMENT_ID } from './fixtures/corpus'

/**
 * The five acts a reader was missing (ADR-0109), driven in the assembled bundle.
 *
 * A component test proves the menu calls its handler; only the browser proves the file
 * leaves with a name, the chat opens already narrowed, and the report's next page arrives
 * on screen with its editor open.
 */
const MENU = 'Действия с документом'

test.beforeEach(async ({ page }) => {
  await routeApi(page)
})

test('the original leaves as a file, under the name it arrived with', async ({ page }) => {
  await page.goto(`/corpus/${DOCUMENT_ID}`)
  await page.getByRole('button', { name: MENU }).click()

  const waiting = page.waitForEvent('download')
  await page.getByRole('menuitem', { name: 'Скачать оригинал' }).click()
  const file = await waiting

  expect(file.suggestedFilename()).toBe('arendnoe-14-2026.pdf')
})

test('a question about the open document opens the chat with that document attached', async ({
  page,
}) => {
  await page.goto(`/corpus/${DOCUMENT_ID}`)
  await page.getByRole('button', { name: MENU }).click()
  await page.getByRole('menuitem', { name: 'Спросить по документу' }).click()

  await expect(page).toHaveURL(new RegExp(`\\?docs=${DOCUMENT_ID}$`))
  // The attachment is on the composer, not only in the address: the reader can see the scope.
  await expect(page.getByRole('list', { name: 'Вопрос по документам' })).toBeVisible()
})

test('the report offers the next page still owed, and opens it for correction', async ({
  page,
}) => {
  await page.goto(`/corpus/${DOCUMENT_ID}`)

  // The fixture's report asks for pages 2 and 3; the reader is at the top of the document.
  const next = page.getByRole('button', { name: 'Проверить страницу 2' })
  await expect(next).toBeVisible()
  await next.click()

  await expect(page.getByText('Стр. 2 · Правка')).toBeVisible()
  // While a draft is open the step is withdrawn: the next page must not cost this one.
  await expect(page.getByRole('button', { name: /^Проверить страницу/ })).toHaveCount(0)
})

test('a word this document does not have leads to the whole corpus', async ({ page }) => {
  await page.goto(`/corpus/${DOCUMENT_ID}`)
  await page.getByRole('button', { name: 'Найти в тексте документа' }).click()
  await page
    .getByRole('searchbox', { name: 'Найти в тексте документа, включая таблицы' })
    .fill('квазиморфоз')

  await expect(page.getByText('В этом документе совпадений нет.')).toBeVisible()
  await page.getByRole('button', { name: 'Искать во всех документах' }).click()

  await expect(page).toHaveURL(/\/search\?q=/)
  await expect(page.getByRole('searchbox', { name: 'Что найти' })).toHaveValue('квазиморфоз')
})

test('a dead end leaves the reader their query field on a 320px phone', async ({ page }) => {
  // The first attempt put «Искать везде» inside the capsule: with the count, the arrows and
  // «Страницы» beside it, the field the reader types in measured zero pixels (ADR-0109).
  await page.setViewportSize({ width: 320, height: 700 })
  await page.goto(`/corpus/${DOCUMENT_ID}`)
  await page.getByRole('button', { name: 'Найти в тексте документа' }).click()
  const field = page.getByRole('searchbox', { name: 'Найти в тексте документа, включая таблицы' })
  await field.fill('квазиморфоз')

  await expect(page.getByText('В этом документе совпадений нет.')).toBeVisible()
  const box = await field.boundingBox()
  expect(box!.width).toBeGreaterThanOrEqual(100)
  // Nothing may push the page sideways: the way out is a row, not a wider strip.
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
})

test('the place is copied as a link, and the copy says it happened', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await page.goto(`/corpus/${DOCUMENT_ID}?view=scan`)
  await page.getByRole('button', { name: MENU }).click()
  await page.getByRole('menuitem', { name: 'Скопировать ссылку' }).click()

  await expect(page.getByText('Ссылка скопирована')).toBeVisible()
  const copied = await page.evaluate(() => navigator.clipboard.readText())
  // The address is the place: the view the reader chose travels with the link.
  expect(copied).toContain(`/corpus/${DOCUMENT_ID}?view=scan`)
})
