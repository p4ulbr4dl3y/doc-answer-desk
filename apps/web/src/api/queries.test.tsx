// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'

import { useDocumentRefs } from './queries'

const listDocuments = vi.hoisted(() => vi.fn())
vi.mock('@/api/corpus', () => ({ listDocuments }))

describe('useDocumentRefs', () => {
  it('names ten documents in one read, not ten', async () => {
    listDocuments.mockResolvedValue({
      namespace: 'docs',
      total: 2,
      next_after: null,
      facets: {},
      documents: [
        {
          document_id: 'a',
          display_name: 'Договор',
          source_name: 'dogovor.pdf',
          source: 'upload:dogovor.pdf',
          chunks: 3,
          page_from: 0,
          page_to: 5,
          pages: 6,
          heading: '',
          origin: 'upload',
          attrs: {},
          content_hash: '',
          title: '',
          title_source: '',
          added_at: '2026-01-01T00:00:00Z',
        },
        {
          document_id: 'b',
          display_name: 'Акт',
          source_name: 'akt.pdf',
          source: 'upload:akt.pdf',
          chunks: 1,
          page_from: 0,
          page_to: 0,
          pages: 1,
          heading: '',
          origin: 'upload',
          attrs: {},
          content_hash: '',
          title: '',
          title_source: '',
          added_at: '2026-01-01T00:00:00Z',
        },
      ],
    })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    )
    const hits = [{ document_id: 'a' }, { document_id: 'b' }, { document_id: 'a' }]

    const { result } = renderHook(() => useDocumentRefs(hits), { wrapper })
    await waitFor(() => expect(result.current.get('a')?.name).toBe('Договор'))

    // One request for the whole list: the per-id `GET /pages?from=0&to=0` read was one
    // request per row for a name and a page count.
    expect(listDocuments).toHaveBeenCalledTimes(1)
    expect(listDocuments.mock.calls[0]?.[0]).toMatchObject({ ids: ['a', 'b'] })
    expect(result.current.get('a')?.pages).toBe(6)
    expect(result.current.get('b')?.pages).toBe(1)
  })

  it('reports an id the corpus no longer holds as missing, not as a document', async () => {
    listDocuments.mockResolvedValue({
      namespace: 'docs',
      total: 0,
      next_after: null,
      facets: {},
      documents: [],
    })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    )

    const { result } = renderHook(() => useDocumentRefs([{ document_id: 'gone' }]), { wrapper })
    await waitFor(() => expect(listDocuments).toHaveBeenCalled())
    await waitFor(() => expect(result.current.has('gone')).toBe(true))
    expect(result.current.get('gone')).toBeNull()
  })
})
