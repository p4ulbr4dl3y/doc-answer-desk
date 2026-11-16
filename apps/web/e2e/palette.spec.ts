import { expect, test } from './test'

import { routeInfo } from './fixtures/info'

/**
 * `⌘K` is a shortcut, not a search: it opens what the screens already loaded and nothing
 * more. The last test pins that - typing a name must not add a request behind the scenes.
 */
const ME = { kind: 'local', scopes: ['*'] }
const DOCUMENTS = {
  namespace: 'default',
  documents: [
    {
      document_id: 'doc-1',
      display_name: 'Договор аренды',
      title: 'Договор аренды',
      source_name: 'dogovor.pdf',
      page_from: 0,
      page_to: 0,
      chunks: 1,
      origin: 'upload',
      title_source: 'ocr',
      attrs: { collection: '2026' },
    },
  ],
  total: 1,
  next_after: null,
}
const SESSIONS = {
  sessions: [
    {
      session_id: 'session-1',
      title: 'Сроки оплаты',
      started_at: '2026-11-01T08:00:00Z',
      model: 'fake',
      namespace: 'default',
      pipeline_hash: 'hash',
    },
  ],
}
const JOBS = { jobs: [] }
const PAGES = {
  namespace: 'default',
  document_id: 'doc-1',
  source: 'upload:dogovor.pdf',
  source_name: 'dogovor.pdf',
  content_hash: 'a'.repeat(64),
  media_type: 'application/pdf',
  display_name: 'Договор аренды',
  title: 'Договор аренды',
  title_source: 'ocr',
  heading: '',
  origin: 'upload',
  page_count: 0,
  pages: [],
}

test.beforeEach(async ({ page }) => {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: JOBS }))
  await page.route('**/v1/sources', (route) =>
    route.fulfill({ json: { namespace: 'default', sources: [], connector: '', location: '' } }),
  )
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/documents/doc-1/pages**', (route) => route.fulfill({ json: PAGES }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
})

test.beforeEach(async ({ page }) => {
  await routeInfo(page)
})

test('the shortcut opens the palette and Esc puts the cursor back in the question', async ({
  page,
}) => {
  await page.goto('/')

  const composer = page.getByRole('textbox', { name: 'Вопрос' })
  await composer.focus()
  await page.keyboard.press('Control+k')

  const dialog = page.getByRole('dialog', { name: 'Быстрый переход' })
  await expect(dialog).toBeVisible()
  await expect(page.getByRole('group', { name: 'Действия' })).toBeVisible()
  await expect(page.getByRole('group', { name: 'Документы' })).toBeVisible()
  await expect(page.getByRole('group', { name: 'Диалоги' })).toBeVisible()

  await page.getByRole('combobox').fill('договор')
  await page.keyboard.press('Control+k')
  await expect(dialog).toBeHidden()
  await expect(composer).toBeFocused()

  await page.keyboard.press('Control+k')
  await expect(page.getByRole('combobox')).toHaveValue('')
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect(composer).toBeFocused()
})

test('typing a document name and pressing Enter opens that document', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('textbox', { name: 'Вопрос' })).toBeVisible()
  await page.keyboard.press('Control+k')

  await page.getByRole('combobox').fill('договор')
  await expect(page.getByRole('option', { name: /Договор аренды/ })).toBeVisible()
  await page.keyboard.press('Enter')

  await expect(page).toHaveURL(/\/corpus\/doc-1/)
})

test('the shortcut opens the same list, and an action navigates', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('textbox', { name: 'Вопрос' })).toBeVisible()
  await page.keyboard.press('Control+k')

  await expect(page.getByRole('dialog', { name: 'Быстрый переход' })).toBeVisible()
  await page.getByRole('combobox').fill('загруз')
  await page.keyboard.press('Enter')

  await expect(page).toHaveURL(/\/queue/)
})

test('the palette adds no request of its own', async ({ page }) => {
  const requested: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    // The app's own JSON calls start at the root; assets and the SPA document do not.
    if (
      !path.startsWith('/assets') &&
      !path.startsWith('/@') &&
      path !== '/' &&
      path !== '/queue'
    ) {
      requested.push(path)
    }
  })

  await page.goto('/')
  await expect(page.getByRole('textbox', { name: 'Вопрос' })).toBeVisible()
  await page.keyboard.press('Control+k')
  await page.getByRole('combobox').fill('договор')
  await page.keyboard.press('Escape')

  expect(
    requested.filter((path) => path.startsWith('/v1/search') || path.startsWith('/v1/ask')),
  ).toEqual([])
})
