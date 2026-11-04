// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { DocumentInfo } from '@/api/types'
import { CorpusScreen } from '@/routes/CorpusScreen'

const hooks = vi.hoisted(() => ({
  useMe: vi.fn(),
  useCorpusIndex: vi.fn(),
  useDeleteDocument: vi.fn(),
  useUpdateDocumentMeta: vi.fn(),
}))

vi.mock('@/api/queries', () => ({
  can: () => true,
  documentsOf: (data: { pages: { documents: DocumentInfo[] }[] } | undefined) =>
    data?.pages.flatMap((page) => page.documents) ?? [],
  useMe: hooks.useMe,
  useCorpusIndex: hooks.useCorpusIndex,
  useDeleteDocument: hooks.useDeleteDocument,
  useUpdateDocumentMeta: hooks.useUpdateDocumentMeta,
}))

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  useSearch: () => ({}),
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

function given(documents: DocumentInfo[], total = documents.length): void {
  hooks.useMe.mockReturnValue({ data: { kind: 'token', scopes: ['search', 'ingest'] } })
  hooks.useCorpusIndex.mockReturnValue({
    data: { pages: [{ namespace: 'n', documents, total, next_after: null }] },
    isPending: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
    fetchNextPage: vi.fn(),
    isFetchingNextPage: false,
  })
  hooks.useDeleteDocument.mockReturnValue({ mutate: vi.fn(), mutateAsync: vi.fn() })
  hooks.useUpdateDocumentMeta.mockReturnValue({ mutate: vi.fn(), mutateAsync: vi.fn() })
}

describe('the documents screen', () => {
  beforeEach(() => {
    vi.clearAllMocks()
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
})
