import { expect, test } from '@playwright/test'

/**
 * The API is replaced by fixtures: this suite catches a blank screen, a broken route and a
 * layout that collapses on a phone. Anything that needs real retrieval belongs in the
 * Python e2e suite.
 */
const ME = { kind: 'local', scopes: ['*'] }
const EMPTY_DOCUMENTS = {
  namespace: 'default',
  documents: [],
  total: 0,
  next_after: null,
}
const EMPTY_SESSIONS = { sessions: [] }
const EMPTY_JOBS = { jobs: [] }
const SOURCES = { namespace: 'default', sources: [], connector: '', location: '' }
const INFO = {
  namespace: 'default',
  corpus: 'default',
  corpus_version: '1',
  index_hash: 'hash',
  pipeline_hash: 'hash',
  stages: [],
}

test.beforeEach(async ({ page }) => {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: EMPTY_DOCUMENTS }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: EMPTY_SESSIONS }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: EMPTY_JOBS }))
  await page.route('**/sources**', (route) => route.fulfill({ json: SOURCES }))
  await page.route('**/info', (route) => route.fulfill({ json: INFO }))
})

test('the workspace renders and navigates between chat, corpus and queue', async ({ page }) => {
  await page.goto('/')

  await expect(page.getByRole('heading', { name: 'Что найти в документах?' })).toBeVisible()
  await expect(page.getByText('Документов пока нет.')).toBeVisible()

  await page.getByRole('link', { name: 'Документы' }).first().click()
  await expect(page).toHaveURL(/\/corpus/)

  await page.getByRole('link', { name: 'Загрузка' }).first().click()
  await expect(page).toHaveURL(/\/queue/)
  await expect(page.getByRole('heading', { name: 'Загрузка документов' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Папка с документами' })).toHaveCount(0)
})

test('a phone still gets the bottom tab bar and a usable composer', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 })
  await page.goto('/')

  await expect(page.getByRole('navigation', { name: 'Основная навигация' }).last()).toBeVisible()
  await expect(page.getByRole('textbox')).toBeVisible()
})
