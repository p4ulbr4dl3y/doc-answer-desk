// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from '@tanstack/react-router'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/api/client'
import * as original from '@/api/original'
import * as download from '@/lib/download'
import { ApiError } from '@/lib/errors'
import { chatSearch, documentSearch, searchSearch, stringifySearch } from '@/lib/search'

import { DocumentScreen } from './DocumentScreen'

const PAGES: Awaited<ReturnType<typeof api.documentPages>> = {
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
  page_count: 1,
  readings: [],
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
          text_plain: 'Оплата в течение 30 календарных дней.',
          bbox: [100, 200, 900, 300],
          tables: [],
        },
      ],
    },
  ],
}

function mountDocument(initialEntry: string) {
  const history = createMemoryHistory({ initialEntries: [initialEntry] })
  const rootRoute = createRootRoute()
  const documentRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/corpus/$documentId',
    validateSearch: documentSearch,
    component: DocumentScreen,
  })
  // The two places the new actions leave for. They are destinations here, not screens:
  // what the test reads is the address the document sent the reader to.
  const chatRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    validateSearch: chatSearch,
    component: () => <p>Чат</p>,
  })
  const searchRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/search',
    validateSearch: searchSearch,
    component: () => <p>Поиск</p>,
  })
  const router = createRouter({
    routeTree: rootRoute.addChildren([documentRoute, chatRoute, searchRoute]),
    history,
    stringifySearch,
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return { ...view, history, router }
}

function mockBackend({ hasRaster = true }: { hasRaster?: boolean } = {}) {
  window.scrollTo = vi.fn()
  vi.spyOn(api, 'me').mockResolvedValue({ kind: 'local', scopes: ['*'] } as never)
  vi.spyOn(api, 'documentPages').mockImplementation(async (documentId) => ({
    ...PAGES,
    document_id: documentId,
  }))
  vi.spyOn(api, 'documentReview').mockImplementation(
    async (documentId) =>
      ({
        namespace: 'default',
        document_id: documentId,
        corrected: 0,
        pages: [],
      }) as never,
  )
  if (hasRaster) {
    vi.spyOn(api, 'pageImage').mockResolvedValue(new Blob(['scan'], { type: 'image/png' }))
  } else {
    vi.spyOn(api, 'pageImage').mockRejectedValue(
      new ApiError('Скана нет', { code: 'source_gone', status: 410 }),
    )
  }
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('DocumentScreen view persistence', () => {
  it('keeps the scan tab across a reload via URL search params and starts another document in text', async () => {
    mockBackend({ hasRaster: true })
    const first = mountDocument('/corpus/doc-1')

    const textTab = await screen.findByRole('button', { name: 'Текст' })
    expect(textTab).toHaveAttribute('aria-pressed', 'true')

    await userEvent.click(screen.getByRole('button', { name: 'Скан' }))
    await waitFor(() => expect(first.history.location.href).toBe('/corpus/doc-1?view=scan'))
    expect(await screen.findByAltText('Скан, стр. 1')).toBeInTheDocument()

    // Simulate a full browser reload at the current URL.
    const reloadedHref = first.history.location.href
    first.unmount()

    const reloaded = mountDocument(reloadedHref)
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Скан' })).toHaveAttribute('aria-pressed', 'true'),
    )
    expect(await screen.findByAltText('Скан, стр. 1')).toBeInTheDocument()

    // Navigating to a plain link for another document still opens in text mode.
    await reloaded.router.navigate({ to: '/corpus/$documentId', params: { documentId: 'doc-2' } })
    await waitFor(() => expect(reloaded.history.location.href).toBe('/corpus/doc-2'))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Текст' })).toHaveAttribute('aria-pressed', 'true'),
    )
  })

  it('falls back to text when ?view=scan is opened on a document without a scan', async () => {
    mockBackend({ hasRaster: false })
    mountDocument('/corpus/doc-text?view=scan')

    expect(await screen.findByText('Оплата в течение 30 календарных дней.')).toBeInTheDocument()
    await waitFor(() => expect(api.pageImage).toHaveBeenCalled())
    expect(screen.queryByRole('group', { name: 'Как показать страницу' })).not.toBeInTheDocument()
  })

  it('restores document scroll position on reload once and leaves fresh visits at the top', async () => {
    window.sessionStorage.clear()
    mockBackend({ hasRaster: true })
    let navType: PerformanceNavigationTiming['type'] = 'navigate'
    const origGetEntries = performance.getEntriesByType.bind(performance)
    vi.spyOn(performance, 'getEntriesByType').mockImplementation((type) =>
      type === 'navigation'
        ? ([{ type: navType }] as unknown as PerformanceEntryList)
        : origGetEntries(type),
    )

    const first = mountDocument('/corpus/doc-1')
    await waitFor(() =>
      expect(screen.getByText('Оплата в течение 30 календарных дней.')).toBeInTheDocument(),
    )

    Object.defineProperty(window, 'scrollY', { value: 1450, configurable: true })
    window.dispatchEvent(new Event('pagehide'))
    first.unmount()

    Object.defineProperty(window, 'scrollY', { value: 0, configurable: true })
    navType = 'reload'
    const scrollTo = vi.fn()
    window.scrollTo = scrollTo

    const reloaded = mountDocument('/corpus/doc-1')
    await screen.findByText('Оплата в течение 30 календарных дней.')
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith(0, 1450))
    reloaded.unmount()

    // Consumed once: a subsequent visit does not jump back to 1450.
    scrollTo.mockClear()
    const fresh = mountDocument('/corpus/doc-1')
    await screen.findByText('Оплата в течение 30 календарных дней.')
    expect(scrollTo).not.toHaveBeenCalledWith(0, 1450)
    fresh.unmount()
  })

  it('guards unsaved page edits against reload, view switches, and route leave', async () => {
    mockBackend({ hasRaster: true })
    const mounted = mountDocument('/corpus/doc-1')

    await screen.findByText('Оплата в течение 30 календарных дней.')
    await userEvent.click(screen.getByRole('button', { name: 'Правка страницы 1' }))

    const textarea = await screen.findByRole('textbox', { name: 'Текст блока 1' })
    await userEvent.type(textarea, ' Исправлено.')

    // Browser reload / tab close is guarded via beforeunload.
    const unload = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(unload)
    expect(unload.defaultPrevented).toBe(true)

    // Switching to «Скан» would unmount the editor, so it asks first and «Остаться» keeps the draft.
    await userEvent.click(screen.getByRole('button', { name: 'Скан' }))
    expect(await screen.findByText(/Уйти без сохранения правок/)).toBeInTheDocument()
    expect(mounted.history.location.href).toBe('/corpus/doc-1')
    await userEvent.click(screen.getByRole('button', { name: 'Остаться' }))
    await waitFor(() =>
      expect(screen.queryByText(/Уйти без сохранения правок/)).not.toBeInTheDocument(),
    )
    expect(screen.getByRole('textbox', { name: 'Текст блока 1' })).toHaveValue(
      'Оплата в течение 30 календарных дней. Исправлено.',
    )

    // Navigating to another document also blocks until «Уйти» is confirmed.
    void mounted.router.navigate({ to: '/corpus/$documentId', params: { documentId: 'doc-2' } })
    expect(await screen.findByText(/Уйти без сохранения правок/)).toBeInTheDocument()
    expect(mounted.history.location.href).toBe('/corpus/doc-1')

    await userEvent.click(await screen.findByRole('button', { name: 'Уйти' }))
    await waitFor(() => expect(mounted.history.location.href).toBe('/corpus/doc-2'))
  })
})

describe('DocumentScreen, the acts the reader was missing', () => {
  it('sends a question about the open document to the chat with that document attached', async () => {
    mockBackend()
    const mounted = mountDocument('/corpus/doc-1')
    await screen.findByText('Оплата в течение 30 календарных дней.')

    await userEvent.click(screen.getByRole('button', { name: 'Действия с документом' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Спросить по документу' }))

    // The attachment is the address: the chat opens already narrowed to this document.
    await waitFor(() => expect(mounted.history.location.href).toBe('/?docs=doc-1'))
  })

  it('takes a word this document does not have to the whole corpus', async () => {
    mockBackend()
    const mounted = mountDocument('/corpus/doc-1')
    await screen.findByText('Оплата в течение 30 календарных дней.')

    await userEvent.click(screen.getByRole('button', { name: 'Найти в тексте документа' }))
    await userEvent.type(
      screen.getByRole('searchbox', { name: 'Найти в тексте документа, включая таблицы' }),
      'пени',
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Искать во всех документах' }))

    await waitFor(() =>
      expect(mounted.history.location.href).toBe(`/search?q=${encodeURIComponent('пени')}`),
    )
  })

  it('downloads the original under the name it arrived with', async () => {
    mockBackend()
    const bytes = new Blob(['%PDF-1.7'], { type: 'application/pdf' })
    const raw = vi.spyOn(original, 'documentRaw').mockResolvedValue(bytes)
    const saveAs = vi.spyOn(download, 'saveAs').mockImplementation(() => {})
    mountDocument('/corpus/doc-1')
    await screen.findByText('Оплата в течение 30 календарных дней.')

    await userEvent.click(screen.getByRole('button', { name: 'Действия с документом' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Скачать оригинал' }))

    await waitFor(() => expect(saveAs).toHaveBeenCalledWith(bytes, 'dogovor.pdf'))
    expect(raw).toHaveBeenCalledWith('doc-1')
  })

  it('says so in words when the file did not come', async () => {
    mockBackend()
    vi.spyOn(original, 'documentRaw').mockRejectedValue(
      new ApiError('Файл недоступен', { code: 'source_gone', status: 410 }),
    )
    mountDocument('/corpus/doc-1')
    await screen.findByText('Оплата в течение 30 календарных дней.')

    await userEvent.click(screen.getByRole('button', { name: 'Действия с документом' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Скачать оригинал' }))

    expect(await screen.findByText('Оригинал не скачался')).toBeInTheDocument()
  })

  it('shows the scan for a zero-block page when ?view=scan is active', async () => {
    mockBackend({ hasRaster: true })
    vi.spyOn(api, 'documentPages').mockResolvedValue({
      ...PAGES,
      pages: [{ index: 0, width: 1000, height: 1400, blocks: [] }],
    })
    mountDocument('/corpus/doc-1?view=scan')

    expect(await screen.findByAltText('Скан, стр. 1')).toBeInTheDocument()
    expect(screen.queryByText(/На этой странице текста нет/)).not.toBeInTheDocument()
  })

  it('aligns DocumentHeader and ReadingList inside the same flex-1 column beside OutlineRail', async () => {
    mockBackend({ hasRaster: true })
    vi.spyOn(api, 'documentPages').mockResolvedValue({
      ...PAGES,
      pages: [
        {
          index: 0,
          width: 1000,
          height: 1400,
          blocks: [
            {
              block_id: 'h1',
              type: 'title',
              text: 'Раздел 1',
              text_plain: 'Раздел 1',
              bbox: [100, 100, 900, 150],
              tables: [],
            },
            {
              block_id: 'h2',
              type: 'title',
              text: 'Раздел 2',
              text_plain: 'Раздел 2',
              bbox: [100, 200, 900, 250],
              tables: [],
            },
          ],
        },
      ],
    })
    const { container } = mountDocument('/corpus/doc-1')
    const list = await screen.findByRole('heading', { name: 'Договор аренды' })
    const docStart = container.querySelector('#doc-start')
    const mainColumn = docStart?.parentElement
    expect(mainColumn?.contains(list)).toBe(true)
    expect(mainColumn?.className).toContain('flex-1')
  })

  it('reserves the view-switch strip while a PDF scan probe is pending, and skips it for plain text', async () => {
    window.scrollTo = vi.fn()
    vi.spyOn(api, 'me').mockResolvedValue({ kind: 'local', scopes: ['*'] } as never)
    vi.spyOn(api, 'documentPages').mockResolvedValue(PAGES)
    vi.spyOn(api, 'documentReview').mockResolvedValue({
      namespace: 'default',
      document_id: 'doc-1',
      corrected: 0,
      pages: [],
    } as never)

    let resolveRaster!: (blob: Blob) => void
    vi.spyOn(api, 'pageImage').mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveRaster = resolve
        }),
    )

    const pdf = mountDocument('/corpus/doc-1')
    expect(await screen.findByText('Оплата в течение 30 календарных дней.')).toBeInTheDocument()
    expect(pdf.container.querySelector('[data-scan-bar-placeholder="true"]')).not.toBeNull()
    expect(screen.queryByRole('group', { name: 'Как показать страницу' })).not.toBeInTheDocument()

    resolveRaster(new Blob(['scan'], { type: 'image/png' }))
    expect(await screen.findByRole('group', { name: 'Как показать страницу' })).toBeInTheDocument()
    expect(pdf.container.querySelector('[data-scan-bar-placeholder="true"]')).toBeNull()
    pdf.unmount()

    vi.spyOn(api, 'documentPages').mockResolvedValue({ ...PAGES, media_type: 'text/plain' })
    const txt = mountDocument('/corpus/doc-txt')
    expect(await screen.findByText('Оплата в течение 30 календарных дней.')).toBeInTheDocument()
    expect(txt.container.querySelector('[data-scan-bar-placeholder="true"]')).toBeNull()
    txt.unmount()
  })
})
