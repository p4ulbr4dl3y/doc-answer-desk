// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SearchScreen } from './SearchScreen'

const links = vi.hoisted(() => [] as { search?: Record<string, unknown> }[])

vi.mock('@tanstack/react-router', () => ({
  Link: ({
    children,
    search,
    ...rest
  }: {
    children: React.ReactNode
    search?: Record<string, unknown>
  }) => {
    links.push({ search })
    return <a {...rest}>{children}</a>
  },
  useSearch: () => ({ q: params.q, k: 10 }),
  useNavigate: () => () => undefined,
}))

const params = vi.hoisted(() => ({ q: '' as string | undefined }))

const search = vi.hoisted(() => ({
  data: undefined as unknown,
  isPending: true,
  isError: false,
  error: null as unknown,
  refetch: () => undefined,
}))

vi.mock('@/api/queries', () => ({
  can: () => true,
  useMe: () => ({ data: { scopes: ['search'] }, isPending: false, isError: false }),
  useChunkSearch: () => search,
  useDocumentRefs: () => new Map(),
}))

vi.mock('@/hooks/usePageTitle', () => ({ usePageTitle: () => undefined }))

beforeEach(() => {
  links.length = 0
  params.q = undefined
  search.data = undefined
  search.isPending = true
  search.isError = false
})

describe('SearchScreen', () => {
  it('says nothing to a screen reader until something is asked', () => {
    render(<SearchScreen />)

    // An idle query is still `isPending` — React Query's word for "no data yet" — so the
    // status line announced a search on an empty screen, before anyone had typed.
    expect(screen.getByRole('status')).toHaveTextContent('')
  })

  it('says that it is searching while it is', () => {
    params.q = 'сроки оплаты'
    render(<SearchScreen />)

    expect(screen.getByRole('status')).toHaveTextContent('Ищу в документах')
  })

  it('uses the server verdict, not words in the printed fragment', async () => {
    params.q = 'оплата'
    search.isPending = false
    search.data = {
      total: 1,
      hits: [
        {
          chunk_id: 'c1',
          document_id: 'doc1',
          page_from: 0,
          page_to: 0,
          score: 1,
          score_kind: 'cosine',
          source: '',
          text: 'Оплата',
          text_plain: 'Оплата',
          snippet: 'Оплата',
          snippet_plain: 'Оплата',
          block_ids: [],
          matched: false,
        },
      ],
    }
    render(<SearchScreen />)
    expect(screen.getByRole('status')).toHaveTextContent('В найденных местах нет слов запроса')
    await userEvent.click(screen.getByRole('button', { name: 'Показать ближайшее по смыслу (1)' }))
    expect(screen.getByText('Оплата')).toBeInTheDocument()
  })

  it('opens the passage the row quotes, not the top of its page', () => {
    params.q = 'оплата'
    search.isPending = false
    search.data = {
      total: 1,
      hits: [
        {
          chunk_id: 'c1',
          document_id: 'doc1',
          page_from: 2,
          page_to: 2,
          score: 1,
          score_kind: 'cosine',
          source: '',
          text: 'Оплата',
          text_plain: 'Оплата',
          snippet: 'Оплата',
          snippet_plain: 'Оплата',
          block_ids: ['b7', 'b8'],
          matched: true,
        },
      ],
    }
    render(<SearchScreen />)

    // The same address a citation carries (ADR-0096): a row that opened only the page made
    // the reader hunt for the words it had just quoted.
    const toPassage = links.find((link) => link.search?.blocks)?.search
    expect(toPassage).toMatchObject({ page_from: 2, page_to: 2, blocks: ['b7', 'b8'] })
  })

  it('says how much is behind a cut list instead of guessing', () => {
    params.q = 'оплата'
    search.isPending = false
    search.data = {
      total: 14,
      hits: [
        {
          chunk_id: 'c1',
          document_id: 'doc1',
          page_from: 0,
          page_to: 0,
          score: 1,
          score_kind: 'cosine',
          source: '',
          text: 'Оплата',
          text_plain: 'Оплата',
          snippet: 'Оплата',
          snippet_plain: 'Оплата',
          block_ids: [],
          matched: true,
        },
      ],
    }
    render(<SearchScreen />)

    // A list exactly `k` rows long used to be an educated guess: «may have been cut».
    expect(screen.getByText(/ещё 13 мест/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Показать ещё' })).toBeInTheDocument()
  })

  it('offers nothing more when the window is the whole answer', () => {
    params.q = 'оплата'
    search.isPending = false
    search.data = {
      total: 1,
      hits: [
        {
          chunk_id: 'c1',
          document_id: 'doc1',
          page_from: 0,
          page_to: 0,
          score: 1,
          score_kind: 'cosine',
          source: '',
          text: 'Оплата',
          text_plain: 'Оплата',
          snippet: 'Оплата',
          snippet_plain: 'Оплата',
          block_ids: [],
          matched: true,
        },
      ],
    }
    render(<SearchScreen />)

    expect(screen.queryByRole('button', { name: 'Показать ещё' })).not.toBeInTheDocument()
  })

  it('does not ask the server for a question the reader has not sent', async () => {
    render(<SearchScreen />)

    const field = screen.getByRole('searchbox', { name: 'Что найти' })
    await userEvent.type(field, 'оплаты')
    // Typing fills the field; the screen searches when the reader says so.
    expect(screen.getByRole('status')).toHaveTextContent('')
  })
})
