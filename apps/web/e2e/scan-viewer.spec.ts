import { expect, test } from './test'

/**
 * The source dock leads to the cited document page, and its text/scan modes render from the
 * same page geometry.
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
    },
  ],
  total: 1,
  next_after: null,
}
const SESSIONS = { sessions: [] }
const INFO = {
  namespace: 'default',
  corpus: 'default',
  corpus_version: '1',
  index_hash: 'hash',
  pipeline_hash: 'hash',
  stages: [],
}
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
      body: [
        { kind: 'text', number: 0, text: 'Оплата - 30 дней ' },
        { kind: 'citation', number: 1, text: '' },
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
          snippet_plain: 'Оплата в течение 30 дней.',
          source: 'upload:dogovor.pdf',
          block_ids: ['b1'],
          document_title: 'Договор аренды',
          file_label: 'dogovor.pdf',
          page_count: 1,
          evidence_empty: false,
          evidence_spans: [],
          evidence_terms: [],
          evidence_trivial: false,
          highlight_terms: [],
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
  file_label: 'dogovor.pdf',
  content_hash: 'a'.repeat(64),
  media_type: 'application/pdf',
  display_name: 'Договор аренды',
  title: 'Договор аренды',
  title_source: 'ocr',
  heading: '',
  origin: 'upload',
  page_count: 1,
  has_scan: true,
  leading_title_block_id: '',
  outline: [],
  pages: [
    {
      index: 0,
      width: 1000,
      height: 1400,
      blocks: [
        {
          block_id: 'b1',
          kind: 'paragraph',
          tight: false,
          type: 'text',
          text: 'Оплата в течение 30 календарных дней.',
          bbox: [100, 200, 900, 300],
          tables: [],
        },
        {
          block_id: 'b2',
          kind: 'paragraph',
          tight: false,
          type: 'text',
          text: 'Арендатор подписывает акт.',
          bbox: [100, 400, 900, 500],
          tables: [],
        },
      ],
    },
  ],
}

// Six pages make a jump useful: short documents leave the range form out of the toolbar.
const MULTI_PAGES = {
  ...PAGES,
  page_count: 6,
  pages: Array.from({ length: 6 }, (_, index) =>
    index === 0 ? PAGES.pages[0] : { ...PAGES.pages[0], index, blocks: [] },
  ),
}

// Match the API page's 1000×1400 geometry. A 1×1 image stretches to a square and makes
// the OCR boxes look misaligned even though the page and its overlay use the same fractions.
const PAGE_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="1400" viewBox="0 0 1000 1400"><rect width="1000" height="1400" fill="#fffdf8"/></svg>'

test.beforeEach(async ({ page }) => {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: { jobs: [] } }))
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/documents/doc-1/pages**', (route) => route.fulfill({ json: PAGES }))
  // Registered after the page window: a more specific route wins in Playwright.
  await page.route('**/documents/doc-1/pages/*/image**', (route) =>
    route.fulfill({ status: 200, contentType: 'image/svg+xml', body: PAGE_SVG }),
  )
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/sessions/*', (route) => route.fulfill({ json: SESSION }))
  await page.route('**/info', (route) => route.fulfill({ json: INFO }))
})

test('a citation links to its document page and the page can be read as a scan', async ({
  page,
}) => {
  await page.goto('/chat/session-1?open=doc-1:0:0&tab=doc-1:0:0')

  const dock = page.getByRole('complementary', { name: 'Проверка источников' })
  await expect(dock.getByText('Оплата в течение 30 дней.')).toBeVisible()
  await dock.getByRole('link', { name: /Открыть страницу/ }).click()
  await expect(page).toHaveURL(/\/corpus\/doc-1\?page_from=0&page_to=0/)
  await expect(page.getByRole('heading', { name: 'Договор аренды' })).toBeVisible()

  await page.getByRole('button', { name: 'Скан', exact: true }).click()
  await expect(page).toHaveURL(/\/corpus\/doc-1\?page_from=0&page_to=0&blocks=b1&view=scan/)
  await expect(page.getByAltText('Скан, стр. 1')).toBeVisible()
  await expect(page.locator('.reading-list > .page-sheet-scan')).toHaveCSS('padding-left', '0px')
  await expect(page.locator('rect[data-block-id="b1"]')).toHaveCount(1)
  await expect(page.locator('rect[data-block-id="b2"]')).toHaveCount(1)

  // Reloading keeps the document on the scan tab instead of resetting to text.
  await page.reload()
  await expect(page.getByRole('button', { name: 'Скан', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await expect(page.getByAltText('Скан, стр. 1')).toBeVisible()
})

test('a long document opens the page jump panel and moves to the chosen page', async ({ page }) => {
  await page.route('**/documents/doc-1/pages**', (route) => route.fulfill({ json: MULTI_PAGES }))
  await page.goto('/corpus/doc-1')

  const trigger = page.getByRole('button', { name: 'Страницы', exact: true })
  await trigger.click()
  await expect(trigger).toHaveAttribute('aria-expanded', 'true')
  const pageField = page.getByRole('spinbutton', { name: 'Страница' })
  await expect(pageField).toBeVisible()

  await trigger.click()
  await expect(trigger).toHaveAttribute('aria-expanded', 'false')
  await expect(pageField).toHaveCount(0)

  await trigger.click()
  await page.getByRole('spinbutton', { name: 'Страница' }).fill('2')
  await page.getByRole('button', { name: 'Открыть', exact: true }).click()

  await expect(page.locator('[data-page-index="1"]').first()).toBeInViewport()
  await expect(trigger).toHaveAttribute('aria-expanded', 'false')
})

test('a one-page document has no page controls at all', async ({ page }) => {
  await page.goto('/corpus/doc-1?page_from=0&page_to=0')

  await expect(page.getByRole('button', { name: 'Страницы', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Весь документ' })).toHaveCount(0)
  await expect(page.getByText(/Показаны:/)).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Позже →' })).toHaveCount(0)
})

test('the split keeps the text and the scan on the same block', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 700 })
  const longText = 'Оплата в течение 30 календарных дней. '.repeat(4)
  // Every block gets its own band on the page, so the scan boxes are distinguishable and
  // the reading line names exactly one of them.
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
        bbox: [100, 100 + block * 100, 900, 180 + block * 100],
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
  await expect(scan.locator('.page-sheet-scan').first()).toHaveCSS('padding-left', '0px')
  await expect(scan.locator('.page-mark').first()).toHaveCSS('padding-left', '20px')

  /** The block under the reading line, and the box the scan highlights for it. */
  const atLine = () =>
    page.evaluate(() => {
      const pane = document.querySelector('[data-pane="text"]') as HTMLElement
      const scanPane = document.querySelector('[data-pane="scan"]') as HTMLElement
      const line = pane.getBoundingClientRect().top + 14
      const scanLine = scanPane.getBoundingClientRect().top + 14
      const block = Array.from(pane.querySelectorAll('[data-block-id]')).find(
        (element) => element.getBoundingClientRect().bottom > line,
      )
      const id = block?.getAttribute('data-block-id') ?? null
      const box = id
        ? (scanPane.querySelector(`[data-block-id="${id}"]`) as SVGRectElement | null)
        : null
      const rect = box?.getBoundingClientRect()
      return {
        id,
        textScroll: pane.scrollTop,
        scanScroll: scanPane.scrollTop,
        active:
          scanPane.querySelector('[data-active="true"]')?.getAttribute('data-block-id') ?? null,
        boxCoversLine: rect ? rect.top <= scanLine + 1 && rect.bottom >= scanLine - 1 : false,
      }
    })

  // The text is the map's index: moving it puts the same block on the scan.
  await text.evaluate((el) => {
    el.scrollTop = 600
  })
  await expect.poll(async () => (await atLine()).scanScroll).toBeGreaterThan(0)
  const fromText = await atLine()
  expect(fromText.id).not.toBeNull()
  expect(fromText.active).toBe(fromText.id)
  expect(fromText.boxCoversLine).toBe(true)

  // And the scan moves the text: both directions share one coordinate.
  const textBeforeScan = fromText.textScroll
  await scan.evaluate((el) => {
    const box = el.querySelector('[data-block-id="b0-2"]')?.getBoundingClientRect()
    const paneTop = el.getBoundingClientRect().top
    if (box) el.scrollTop += box.top - paneTop - 14 + box.height / 2
  })
  await expect.poll(async () => (await atLine()).textScroll).not.toBe(textBeforeScan)
  const fromScan = await atLine()
  expect(fromScan.active).toBe(fromScan.id)
  expect(fromScan.boxCoversLine).toBe(true)

  // The top is the top: either pane returns both to the page's own margin.
  await scan.evaluate((el) => {
    el.scrollTop = 0
  })
  await expect.poll(() => text.evaluate((el) => el.scrollTop)).toBe(0)
  // The page behind the comparison stays put.
  expect(await page.evaluate(() => window.scrollY)).toBe(0)

  await page.getByRole('button', { name: 'Выйти из сравнения' }).click()
  await expect(page.locator('[data-pane]')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Текст', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
})

test('the separator resizes the panes and remembers the ratio', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 700 })
  await page.goto('/corpus/doc-1')
  await page.getByRole('button', { name: 'Скан и текст', exact: true }).click()

  const separator = page.getByRole('separator', { name: 'Изменить высоту панелей' })
  await expect(separator).toHaveAttribute('aria-valuenow', '60')

  await separator.focus()
  await page.keyboard.press('ArrowUp')
  await expect(separator).toHaveAttribute('aria-valuenow', '65')
  await page.keyboard.press('Shift+ArrowDown')
  await expect(separator).toHaveAttribute('aria-valuenow', '55')
  expect(await page.evaluate(() => localStorage.getItem('ocrrag.split.ratio'))).toBe('0.55')

  // Both the comparison mode (?view=split) and the ratio survive a reload.
  await page.reload()
  await expect(page.getByRole('separator', { name: 'Изменить высоту панелей' })).toHaveAttribute(
    'aria-valuenow',
    '55',
  )

  // A double click is the way back to the default split.
  await page.getByRole('separator', { name: 'Изменить высоту панелей' }).dblclick()
  await expect(page.getByRole('separator', { name: 'Изменить высоту панелей' })).toHaveAttribute(
    'aria-valuenow',
    '60',
  )
  expect(await page.evaluate(() => localStorage.getItem('ocrrag.split.ratio'))).toBe('0.6')
})

test('the scan opens in a viewer that zooms and closes with Esc', async ({ page }) => {
  await page.goto('/corpus/doc-1')

  await page.getByRole('button', { name: 'Скан', exact: true }).click()
  await page.getByRole('button', { name: 'Развернуть' }).click()

  const viewer = page.getByRole('dialog', { name: 'Просмотр скана' })
  await expect(viewer).toBeVisible()
  // A fitted A4 page is a thumbnail on a phone; the viewer starts fitted and zooms.
  // The percentage is not a button: plus/minus and the gestures own the scale.
  await expect(viewer.getByRole('button', { name: 'Сбросить масштаб' })).toHaveCount(0)
  const image = viewer.locator('[data-scan-image]')
  await expect(image).toHaveAttribute('style', /scale\(1\)/)
  await viewer.getByRole('button', { name: 'Увеличить' }).click()
  await expect(image).toHaveAttribute('style', /scale\(1\.4\)/)

  await page.keyboard.press('Escape')
  await expect(viewer).toHaveCount(0)
  expect(await page.evaluate(() => document.body.style.overflow)).toBe('')
})
