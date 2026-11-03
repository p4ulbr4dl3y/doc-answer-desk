// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import * as api from '@/api/client'
import { ApiError } from '@/lib/errors'
import type { Block } from '@/lib/document'

import { DocumentView } from './DocumentView'
import type { PageScan } from './DocumentView'

function withQuery() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
}

const SCAN: PageScan = {
  documentId: 'doc-1',
  page: { index: 0, width: 100, height: 100, blocks: [] },
}

const BLOCKS: Block[] = [
  { kind: 'heading', text: 'Раздел 1. Оплата' },
  { kind: 'paragraph', text: 'Оплата в течение 30 календарных дней' },
  {
    kind: 'table',
    rows: [
      { header: true, cells: [{ text: 'Срок', colspan: 1, rowspan: 1, header: true }] },
      { header: false, cells: [{ text: '30', colspan: 1, rowspan: 1, header: false }] },
    ],
  },
]

describe('DocumentView', () => {
  it('renders headings, paragraphs and tables as real elements', () => {
    render(<DocumentView blocks={BLOCKS} query="" />)

    expect(screen.getByRole('heading', { name: 'Раздел 1. Оплата' })).toBeInTheDocument()
    expect(screen.getByText('Оплата в течение 30 календарных дней')).toBeInTheDocument()
    expect(screen.getByRole('table')).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Срок' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: '30' })).toBeInTheDocument()
  })

  it('highlights the query without dropping the surrounding text', () => {
    render(<DocumentView blocks={BLOCKS} query="30" />)

    const marks = screen.getAllByText('30', { selector: 'mark' })
    expect(marks.length).toBeGreaterThan(0)
    expect(screen.getByText(/календарных дней/)).toBeInTheDocument()
  })

  it('offers no scan switch on a page that was added as text', async () => {
    vi.spyOn(api, 'pageImage').mockRejectedValue(
      new ApiError('Скана нет', { code: 'source_gone', status: 410 }),
    )

    render(<DocumentView blocks={BLOCKS} query="" scan={SCAN} />, { wrapper: withQuery() })

    // The text is the page; a switch that only says "нет скана" is not offered at all.
    expect(screen.getByText('Оплата в течение 30 календарных дней')).toBeInTheDocument()
    await waitFor(() => expect(api.pageImage).toHaveBeenCalled())
    expect(screen.queryByRole('group', { name: 'Как показать страницу' })).not.toBeInTheDocument()
  })

  it('keeps the switch when the page has a scan', async () => {
    vi.spyOn(api, 'pageImage').mockResolvedValue(new Blob())

    render(<DocumentView blocks={BLOCKS} query="" scan={SCAN} />, { wrapper: withQuery() })

    expect(await screen.findByRole('group', { name: 'Как показать страницу' })).toBeInTheDocument()
  })
})

afterEach(() => {
  vi.restoreAllMocks()
})
