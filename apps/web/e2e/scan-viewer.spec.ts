import { expect, test } from '@playwright/test'

/**
 * The gate of phase 2: a citation opens the page it came from and marks the exact blocks
 * the answer used, with the scan underneath the text.
 */
const ME = { kind: 'local', scopes: ['*'] }
const DOCUMENTS = {
  namespace: 'default',
  documents: [
    {
      document_id: 'doc-1',
      title: 'Договор аренды',
      source_name: 'dogovor.pdf',
      page_from: 0,
      page_to: 0,
      chunks: 1,
      origin: 'upload',
      title_source: 'ocr',
    },
  ],
  total: 1,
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
      text: 'Оплата - 30 дней [1].',
      ts: '2026-11-01T08:00:01Z',
      citations: [
        {
          chunk_id: 'chunk-1',
          document_id: 'doc-1',
          page_from: 0,
          page_to: 0,
          snippet: 'Оплата в течение 30 дней.',
          source: 'upload:dogovor.pdf',
          block_ids: ['b1'],
        },
      ],
    },
  ],
  next_before: null,
}

const PAGES = {
  namespace: 'default',
  document_id: 'doc-1',
  source: 'upload:dogovor.pdf',
  source_name: 'dogovor.pdf',
  content_hash: 'a'.repeat(64),
  media_type: 'application/pdf',
  title: 'Договор аренды',
  title_source: 'ocr',
  heading: '',
  origin: 'upload',
  page_count: 1,
  pages: [
    {
      index: 0,
      width: 1000,
      height: 1400,
      blocks: [
        {
          block_id: 'b1',
          type: 'text',
          text: 'Оплата в течение 30 календарных дней.',
          bbox: [100, 200, 900, 300],
          tables: [],
        },
        {
          block_id: 'b2',
          type: 'text',
          text: 'Арендатор подписывает акт.',
          bbox: [100, 400, 900, 500],
          tables: [],
        },
      ],
    },
  ],
}

// The same document with a second page: the range panel only exists where there is more
// than one page to range over.
const MULTI_PAGES = {
  ...PAGES,
  page_count: 2,
  pages: [PAGES.pages[0], { ...PAGES.pages[0], index: 1, blocks: [] }],
}

// A 1x1 transparent PNG: the browser needs real image bytes, the content is irrelevant.
const PAGE_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
)

test.beforeEach(async ({ page }) => {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: { jobs: [] } }))
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/documents/doc-1/pages**', (route) => route.fulfill({ json: PAGES }))
  // Registered after the page window: a more specific route wins in Playwright.
  await page.route('**/documents/doc-1/pages/*/image**', (route) =>
    route.fulfill({ status: 200, contentType: 'image/png', body: PAGE_PNG }),
  )
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/sessions/*', (route) => route.fulfill({ json: SESSION }))
})

test('a citation opens the page and highlights only the cited block', async ({ page }) => {
  await page.goto('/chat/session-1?open=doc-1:0:0&tab=doc-1:0:0')

  const dock = page.getByRole('complementary', { name: 'Проверка источников' })
  await dock.getByText('Страница целиком').click()
  await expect(dock.getByAltText('Скан, стр. 1')).toBeVisible()
  await expect(dock.locator('[data-block-id="b1"]')).toHaveAttribute('data-active', 'true')
  await expect(dock.locator('[data-block-id="b2"]')).not.toHaveAttribute('data-active', 'true')

  await dock.getByRole('button', { name: 'Текст', exact: true }).click()
  await expect(dock.getByAltText('Скан, стр. 1')).toBeHidden()
  await dock.getByRole('button', { name: 'Скан', exact: true }).click()
  await expect(dock.getByAltText('Скан, стр. 1')).toBeVisible()
})

test('the page range is a panel that closes after choosing a window', async ({ page }) => {
  await page.route('**/documents/doc-1/pages**', (route) => route.fulfill({ json: MULTI_PAGES }))
  await page.goto('/corpus/doc-1')

  const trigger = page.getByRole('button', { name: 'Страницы', exact: true })
  await trigger.click()
  await expect(trigger).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByText('Оставьте поля пустыми, чтобы увидеть весь документ.')).toBeVisible()

  await page.getByRole('button', { name: 'Закрыть страницы' }).click()
  await expect(trigger).toHaveAttribute('aria-expanded', 'false')
  await expect(page.getByText('Оставьте поля пустыми, чтобы увидеть весь документ.')).toHaveCount(0)

  await trigger.click()
  await page.getByLabel('со страницы').fill('1')
  await page.getByRole('button', { name: 'Показать' }).click()

  await expect(page).toHaveURL(/page_from=0/)
  await expect(page.getByText('Пустые поля показывают весь документ.')).toHaveCount(0)
})

test('a one-page document has no page controls at all', async ({ page }) => {
  await page.goto('/corpus/doc-1?page_from=0&page_to=0')

  await expect(page.getByRole('button', { name: 'Страницы', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Весь документ' })).toHaveCount(0)
  await expect(page.getByText(/Показаны:/)).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Позже →' })).toHaveCount(0)
})

test('the split scrolls text and scan on their own and closes on a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 700 })
  const longText = 'Оплата в течение 30 календарных дней. '.repeat(4)
  const tall = {
    ...PAGES,
    page_count: 2,
    pages: [0, 1].map((index) => ({
      ...PAGES.pages[0],
      index,
      blocks: Array.from({ length: 12 }, (_, block) => ({
        block_id: `b${index}-${block}`,
        type: 'text',
        text: longText,
        bbox: [100, 200, 900, 300],
        tables: [],
      })),
    })),
  }
  // The page list only; the raster endpoint has its own route below.
  await page.route(/\/documents\/doc-1\/pages(\?|$)/, (route) => route.fulfill({ json: tall }))
  await page.goto('/corpus/doc-1')

  await page.getByRole('button', { name: 'Скан и текст', exact: true }).click()
  const text = page.locator('[data-pane="text"]')
  const scan = page.locator('[data-pane="scan"]')
  await expect(text).toBeVisible()
  // No iOS rubber-band: a bounce would open a gap between the sheet and the pane edge.
  await expect(text).toHaveCSS('overscroll-behavior-y', 'none')
  await expect(scan).toHaveCSS('overscroll-behavior-y', 'none')

  // Each pane owns its scroll: moving the text leaves the scan where it was.
  await text.evaluate((el) => {
    el.scrollTop = 300
  })
  await expect.poll(() => text.evaluate((el) => el.scrollTop)).toBe(300)
  await expect.poll(() => scan.evaluate((el) => el.scrollTop)).toBe(0)
  await scan.evaluate((el) => {
    el.scrollTop = 120
  })
  await expect.poll(() => scan.evaluate((el) => el.scrollTop)).toBe(120)
  await expect.poll(() => text.evaluate((el) => el.scrollTop)).toBe(300)
  // The page behind the comparison stays put.
  expect(await page.evaluate(() => window.scrollY)).toBe(0)

  await page.getByRole('button', { name: 'Выйти из сравнения' }).click()
  await expect(page.locator('[data-pane]')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Текст', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
})

test('the scan opens in a viewer that zooms and closes with Esc', async ({ page }) => {
  await page.goto('/corpus/doc-1')

  await page.getByRole('button', { name: 'Скан', exact: true }).click()
  await page.getByRole('button', { name: 'Развернуть' }).click()

  const viewer = page.getByRole('dialog', { name: 'Просмотр скана' })
  await expect(viewer).toBeVisible()
  // A fitted A4 page is a thumbnail on a phone; the viewer starts fitted and zooms.
  const zoom = viewer.getByRole('button', { name: 'Сбросить масштаб' })
  await expect(zoom).toHaveText('100%')
  await viewer.getByRole('button', { name: 'Увеличить' }).click()
  await expect(zoom).toHaveText('140%')

  await page.keyboard.press('Escape')
  await expect(viewer).toHaveCount(0)
  expect(await page.evaluate(() => document.body.style.overflow)).toBe('')
})
