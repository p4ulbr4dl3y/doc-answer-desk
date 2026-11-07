// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useCorpusIndex } from '@/api/queries/documents'
import { useChunkSearch } from '@/api/queries/search'

const api = vi.hoisted(() => ({
  listDocuments: vi.fn(),
  search: vi.fn(),
}))

// The transport is stubbed for search; the corpus module for the list. Both wrap the same
// two spies, so a test can assert on the request each hook made.
vi.mock('@/api/client', () => api)
vi.mock('@/api/corpus', () => ({ listDocuments: api.listDocuments }))

function wrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>
  }
}

function freshClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('a changed query keeps the answer already on screen', () => {
  it('does not blank the corpus index while the next search travels', async () => {
    const client = freshClient()
    api.listDocuments.mockResolvedValueOnce({
      namespace: 'n',
      documents: [{ document_id: 'a' }],
      total: 1,
      next_after: null,
    })
    // The second answer never lands: the state we are asserting is the wait itself.
    api.listDocuments.mockImplementationOnce(() => new Promise(() => {}))

    const { result, rerender } = renderHook(({ q }) => useCorpusIndex(q), {
      wrapper: wrapper(client),
      initialProps: { q: 'аренда' },
    })
    await waitFor(() => expect(result.current.data).toBeDefined())

    rerender({ q: 'оплата' })

    await waitFor(() => expect(result.current.isPlaceholderData).toBe(true))
    // The rows and the count stay while the server answers the new query; a skeleton here
    // reads as a list that lost the corpus on every letter.
    expect(result.current.data?.pages[0]?.total).toBe(1)
    expect(api.listDocuments).toHaveBeenLastCalledWith({
      after: undefined,
      limit: 50,
      q: 'оплата',
      sort: 'id',
      origins: [],
      attrs: [],
    })
  })

  it('asks the server again when a chip narrows the corpus', async () => {
    // A filter is part of the query, not a row predicate: the answer must come from the
    // server, which counts the whole corpus rather than the page this screen loaded.
    const client = freshClient()
    api.listDocuments.mockResolvedValueOnce({
      namespace: 'n',
      documents: [{ document_id: 'a' }],
      total: 3,
      next_after: null,
      facets: { origins: [], attrs: [] },
    })
    api.listDocuments.mockImplementationOnce(() => new Promise(() => {}))

    const { result, rerender } = renderHook(
      ({ origins, attrs }: { origins: string[]; attrs: string[] }) =>
        useCorpusIndex('', 'id', 50, true, { origins, attrs }),
      {
        wrapper: wrapper(client),
        initialProps: { origins: [] as string[], attrs: [] as string[] },
      },
    )
    await waitFor(() => expect(result.current.data).toBeDefined())

    rerender({ origins: ['upload'], attrs: ['collection=2026'] })

    await waitFor(() => expect(result.current.isPlaceholderData).toBe(true))
    // The list stays while the narrowed page travels instead of blanking on the click.
    expect(result.current.data?.pages[0]?.total).toBe(3)
    expect(api.listDocuments).toHaveBeenLastCalledWith({
      after: undefined,
      limit: 50,
      q: '',
      sort: 'id',
      origins: ['upload'],
      attrs: ['collection=2026'],
    })
  })

  it('does not blank a wider search window on «Показать ещё»', async () => {
    const client = freshClient()
    api.search.mockResolvedValueOnce({ hits: [{ document_id: 'a' }], total: 1 })
    // `k` is part of the query key, so the wider window is a brand-new request.
    api.search.mockImplementationOnce(() => new Promise(() => {}))

    const { result, rerender } = renderHook(({ k }) => useChunkSearch({ q: 'сроки', k }), {
      wrapper: wrapper(client),
      initialProps: { k: 10 },
    })
    await waitFor(() => expect(result.current.data).toBeDefined())

    rerender({ k: 20 })

    await waitFor(() => expect(result.current.isPlaceholderData).toBe(true))
    expect(result.current.data).toEqual({ hits: [{ document_id: 'a' }], total: 1 })
    expect(api.search).toHaveBeenLastCalledWith({
      query: 'сроки',
      k: 20,
      candidates: undefined,
      maxPerDocument: undefined,
      documentIds: undefined,
    })
  })
})
