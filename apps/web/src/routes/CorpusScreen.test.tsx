// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { DocumentInfo, DocumentFacets } from '@/api/types'
import { CorpusScreen } from '@/routes/CorpusScreen'

const hooks = vi.hoisted(() => ({
  useMe: vi.fn(),
  useCorpusIndex: vi.fn(),
  useBatchDocuments: vi.fn(),
  useUpdateDocumentMeta: vi.fn(),
}))

vi.mock('@/api/queries', () => ({
  can: (me: { scopes?: string[] } | undefined, scope: string) =>
    Boolean(me?.scopes?.some((value) => value === '*' || value === scope)),
  documentsOf: (data: { pages: { documents: DocumentInfo[] }[] } | undefined) =>
    data?.pages.flatMap((page) => page.documents) ?? [],
  useMe: hooks.useMe,
  useCorpusIndex: hooks.useCorpusIndex,
  useBatchDocuments: hooks.useBatchDocuments,
  useUpdateDocumentMeta: hooks.useUpdateDocumentMeta,
}))

const params = vi.hoisted(() => ({ search: {} as Record<string, unknown> }))
const navigateMock = vi.hoisted(() => vi.fn())

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigateMock,
  useSearch: () => params.search,
  Link: ({ to, children }: { to: string; children: React.ReactNode }) => (
    <a href={to}>{children}</a>
  ),
}))

vi.mock('@/hooks/useChromeInset', () => ({ useChromeInset: () => 0 }))
vi.mock('@/hooks/usePageTitle', () => ({ usePageTitle: () => {} }))

function document(id: string): DocumentInfo {
  return {
    document_id: id,
    chunks: 100,
    page_from: 1,
    page_to: 10,
    source: `upload:${id}.pdf`,
    source_name: `${id}.pdf`,
    title: `Документ ${id}`,
    title_source: 'ocr',
    heading: '',
    origin: 'upload',
    attrs: {},
  } as DocumentInfo
}

function given(
  documents: DocumentInfo[],
  total = documents.length,
  {
    hasNextPage = total > documents.length,
    canIngest = true,
    facets = { origins: [], attrs: [] },
  }: { hasNextPage?: boolean; canIngest?: boolean; facets?: DocumentFacets } = {},
): void {
  hooks.useMe.mockReturnValue({
    data: { kind: 'token', scopes: canIngest ? ['search', 'ingest'] : ['search'] },
  })
  hooks.useCorpusIndex.mockReturnValue({
    data: { pages: [{ namespace: 'n', documents, total, next_after: null, facets }] },
    isPending: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
    fetchNextPage: vi.fn(),
    isFetchingNextPage: false,
    hasNextPage,
  })
  hooks.useBatchDocuments.mockReturnValue({ mutate: vi.fn(), mutateAsync: vi.fn() })
  hooks.useUpdateDocumentMeta.mockReturnValue({ mutate: vi.fn(), mutateAsync: vi.fn() })
}

describe('the documents screen', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    params.search = {}
  })

  it('prints the verdict on the page when there is nothing to be in a card', () => {
    // A card is a surface for something to be in. With nothing in it, a border, a heading
    // row and a sentence under a left-aligned heading is furniture — and the heading said
    // the same thing as the sentence.
    given([])
    const { container } = render(<CorpusScreen />)

    expect(container.querySelector('section')).toBeNull()
    expect(screen.getByText('Документов пока нет')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Загрузить' })).toBeTruthy()
  })

  it('keeps the list in a card while it has rows', () => {
    given([document('a1'), document('b2')])
    const { container } = render(<CorpusScreen />)

    expect(container.querySelector('section')).not.toBeNull()
    expect(screen.getAllByRole('link')).toHaveLength(2)
  })

  it('names the scope of the list, not the count that happens to be loaded', () => {
    // `total` is the count behind the search, applied before the cursor. A heading that
    // printed the loaded rows would shrink every time the reader opened another page.
    given([document('a1'), document('b2')], 5)
    render(<CorpusScreen />)

    expect(screen.getByRole('heading', { level: 2 }).textContent).toBe('5 документов')
  })

  it('offers the next page with the count it actually knows', () => {
    given([document('a1')], 5)
    render(<CorpusScreen />)

    expect(screen.getByRole('button', { name: 'Показать ещё (4)' })).toBeTruthy()
  })

  it('prints the count a tag chip arrived with, even while more pages exist', () => {
    // The count describes the corpus behind the query, not the page that happens to be
    // loaded (ADR-0065) — so it is printed the moment it arrives, not after the last page.
    given([document('a1')], 250, {
      hasNextPage: true,
      facets: {
        origins: [],
        attrs: [
          { key: 'collection', value: '2026', count: 240 },
          { key: 'collection', value: '2025', count: 10 },
        ],
      },
    })
    render(<CorpusScreen />)

    expect(screen.getByRole('button', { name: /Коллекция: 2026/ }).textContent).toContain('240')
    expect(screen.getByRole('heading', { level: 2 }).textContent).toBe('250 документов')
  })

  it('never renders origin filter chips even when the server sends origin facets', () => {
    given([document('a1'), document('b2')], 2, {
      facets: {
        origins: [
          { origin: 'upload', count: 1 },
          { origin: 'connector', count: 1 },
        ],
        attrs: [],
      },
    })
    render(<CorpusScreen />)

    expect(screen.queryByRole('button', { name: /Загруженные/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /Из источников/ })).toBeNull()
    expect(screen.queryByRole('group', { name: 'Фильтры' })).toBeNull()
  })

  it('says what a filter left, counted by the server', () => {
    params.search = { tags: ['collection=2027'] }
    given([document('a1')], 1, {
      facets: {
        origins: [],
        attrs: [
          { key: 'collection', value: '2027', count: 1 },
          { key: 'collection', value: '2026', count: 3 },
        ],
      },
    })
    render(<CorpusScreen />)

    expect(screen.getByRole('heading', { level: 2 }).textContent).toBe('Найдено: 1 документ')
    // The alternatives the reader did not pick are still counted: 3 documents exist.
    expect(screen.getByRole('button', { name: /Коллекция: 2026/ }).textContent).toContain('3')
  })

  it('reports a filter that leaves nothing, and keeps the chip that did it', () => {
    params.search = { tags: ['collection=2027'] }
    given([], 0, {
      facets: {
        origins: [],
        attrs: [{ key: 'collection', value: '2027', count: 0 }],
      },
    })
    render(<CorpusScreen />)

    expect(screen.getByText('Под фильтр ничего не подошло')).toBeTruthy()
    // A narrowed list whose chip vanished could not be unnarrowed.
    expect(screen.getByRole('button', { name: /Коллекция: 2027/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Сбросить фильтры' })).toBeTruthy()
  })

  describe('the order of the list', () => {
    const sortOf = () => hooks.useCorpusIndex.mock.lastCall?.[1]
    const today = new Date().toISOString()

    it('asks for the newest documents first unless the link says otherwise', () => {
      // The one order a search box cannot reproduce, and the one a rename does not
      // disturb: a row stays under the hand that just edited its name (ADR-0095).
      given([document('a1'), document('b2')])
      render(<CorpusScreen />)

      expect(sortOf()).toBe('added')
      expect(screen.getByRole('combobox', { name: 'Сортировка' }).textContent).toBe('Сначала новые')
    })

    it('reads by name when the link asks for it', () => {
      params.search = { sort: 'title' }
      given([document('a1'), document('b2')])
      render(<CorpusScreen />)

      expect(sortOf()).toBe('title')
      expect(screen.getByRole('combobox', { name: 'Сортировка' }).textContent).toBe('По названию')
    })

    it('prints the day a row was sorted by, and only under that order', () => {
      given([{ ...document('a1'), added_at: today }, document('b2')])
      const { unmount } = render(<CorpusScreen />)
      expect(screen.getAllByTitle(/ · сегодня$/)).toHaveLength(1)
      unmount()

      params.search = { sort: 'title' }
      render(<CorpusScreen />)
      expect(screen.queryByTitle(/сегодня/)).toBeNull()
    })

    it('offers no order where there is nothing to put in order', () => {
      // A control that cannot change the list is noise: the same rule the chips follow.
      given([document('a1')])
      const { unmount } = render(<CorpusScreen />)
      expect(screen.queryByRole('combobox', { name: 'Сортировка' })).toBeNull()
      unmount()

      given([])
      render(<CorpusScreen />)
      expect(screen.queryByRole('combobox', { name: 'Сортировка' })).toBeNull()
      expect(screen.getByRole('searchbox', { name: 'Найти документ' })).toBeTruthy()
    })

    it('does not bring the control back while the reader types in a one-document corpus', async () => {
      // Whether there is anything to order is a fact about the corpus, not about what a
      // query happens to leave: a control arriving with the first letter would squeeze the
      // field under the cursor.
      const user = userEvent.setup()
      given([document('a1')])
      render(<CorpusScreen />)

      await user.type(screen.getByRole('searchbox', { name: 'Найти документ' }), 'док')
      expect(screen.queryByRole('combobox', { name: 'Сортировка' })).toBeNull()
    })

    it('keeps the control when a query narrows a larger corpus to one row', async () => {
      const user = userEvent.setup()
      given([document('a1'), document('b2')])
      render(<CorpusScreen />)

      await user.type(screen.getByRole('searchbox', { name: 'Найти документ' }), 'a1')
      given([document('a1')])
      await user.type(screen.getByRole('searchbox', { name: 'Найти документ' }), '!')

      expect(screen.getByRole('combobox', { name: 'Сортировка' })).toBeTruthy()
    })

    it('keeps the control until the corpus has answered', () => {
      given([])
      hooks.useCorpusIndex.mockReturnValue({
        ...hooks.useCorpusIndex(),
        data: undefined,
        isPending: true,
      })
      render(<CorpusScreen />)

      expect(screen.getByRole('combobox', { name: 'Сортировка' })).toBeTruthy()
    })
  })

  it('invites only a reader who may upload an empty corpus', () => {
    given([], 0, { canIngest: false })
    render(<CorpusScreen />)

    expect(screen.getByText('Документов пока нет')).toBeTruthy()
    // Everyone else would land on «Загрузка недоступна»: no button for an act they lack.
    expect(screen.queryByRole('button', { name: 'Загрузить' })).toBeNull()
  })

  it('keeps bulk naming and tag assignment out of the selection bar', async () => {
    const user = userEvent.setup()
    const mutateAsync = vi.fn().mockResolvedValue({ job_id: 'job-1' })
    given([
      {
        ...document('a'),
        display_name: 'a.pdf',
        title: 'Договор аренды',
        heading: 'Договор аренды',
      },
    ])
    hooks.useBatchDocuments.mockReturnValue({ mutate: vi.fn(), mutateAsync })
    render(<CorpusScreen />)

    await user.click(screen.getByRole('checkbox', { name: 'Выбрать «a.pdf»' }))

    expect(screen.getByText(/Выбрано:/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Назвать по заголовку/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Теги' })).toBeNull()
    expect(mutateAsync).not.toHaveBeenCalled()
  })

  it('restores the document search query from URL and syncs edits back to ?q=', async () => {
    const user = userEvent.setup()
    params.search = { q: 'договор' }
    given([document('a1')], 1)
    render(<CorpusScreen />)

    const input = screen.getByRole('searchbox', { name: 'Найти документ' })
    expect(input).toHaveValue('договор')
    expect(hooks.useCorpusIndex).toHaveBeenCalledWith('договор', 'added', undefined, true, {
      attrs: undefined,
    })

    await user.clear(input)
    await user.type(input, 'акт')
    const lastCall = navigateMock.mock.calls.at(-1)?.[0] as {
      search: (prev: Record<string, unknown>) => Record<string, unknown>
    }
    expect(lastCall.search({ limit: 100 })).toMatchObject({ limit: 100, q: 'акт' })
  })

  it('holds the card header slot while loading so rows do not jump down when data lands', () => {
    given([])
    hooks.useCorpusIndex.mockReturnValue({
      ...hooks.useCorpusIndex(),
      data: undefined,
      isPending: true,
    })
    const { container } = render(<CorpusScreen />)

    const cardHeader = container.querySelector('section > header')
    const placeholder = container.querySelector('[data-corpus-header-placeholder="true"]')
    expect(cardHeader).not.toBeNull()
    expect(placeholder).not.toBeNull()
    expect(placeholder?.className).toContain('size-11')
    expect(screen.queryByRole('heading', { level: 2 })).toBeNull()
  })
})
