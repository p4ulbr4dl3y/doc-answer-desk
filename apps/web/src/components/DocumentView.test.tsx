// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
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

    // A number is read down its column, and the header is a label, not a sentence.
    // `tabular-nums` is the promise that the digits of one column line up; the table also
    // carries `numeric`, which is the same promise for fonts that prefer the old name.
    expect(screen.getByRole('cell', { name: '30' })).toHaveClass('text-right', 'tabular-nums')
    // The heading is read in the table's own voice, not as a 12px uppercase kicker: the one
    // line that says what the table is was the hardest line in it to read (ADR-0103).
    expect(screen.getByRole('columnheader', { name: 'Срок' })).toHaveClass('font-medium')
    expect(screen.getByRole('columnheader', { name: 'Срок' })).not.toHaveClass('rule-label')
    // A heading stands over its own column's values: "Срок" names a column of numbers
    // ("30"), so it takes the right edge with them (ADR-0103).
    expect(screen.getByRole('columnheader', { name: 'Срок' })).toHaveClass('text-right')
  })

  it('says a table is cut and offers the rest of it', async () => {
    const rows = [
      { header: true, cells: [{ text: 'Срок', colspan: 1, rowspan: 1, header: true }] },
      ...Array.from({ length: 8 }, (_, index) => ({
        header: false,
        cells: [{ text: String(index + 1), colspan: 1, rowspan: 1, header: false }],
      })),
    ]
    render(<DocumentView blocks={[{ kind: 'table', rows }]} query="" />)

    // Eight rows stand, the ninth is behind the cut; the button says how many are behind it,
    // which is a number the reader can check against the table (ADR-0099).
    const more = screen.getByRole('button', { name: 'Показать ещё 2 строки' })
    expect(more).toBeInTheDocument()
    expect(screen.getByText('Показано 7 из 9')).toBeInTheDocument()

    await userEvent.click(more)
    expect(screen.queryByRole('button', { name: /Показать ещё/ })).not.toBeInTheDocument()
    // Opened, the table can be read to the end: the count says the whole table is there.
    expect(screen.getByText('Все 9 строк на экране')).toBeInTheDocument()
  })

  it('gives every table of one block its own id', () => {
    // One store block can hold two `<table>`s. Both used to draw under `block-7`, so the
    // page had two elements with that id and a citation naming block 7 scrolled to the
    // first table whatever the second one said (ADR-0098).
    const rows = [{ header: false, cells: [{ text: '1', colspan: 1, rowspan: 1, header: false }] }]
    const { container } = render(
      <DocumentView
        blocks={[
          { kind: 'table', rows, id: 'b7' },
          { kind: 'table', rows, id: 'b7' },
        ]}
        query=""
      />,
    )

    // The wrapper keeps the citation's own id, and the table under it carries its own:
    // `table-*` is the address a search scrolls to, `block-*` is the one a citation uses.
    const ids = Array.from(container.querySelectorAll('[data-table]')).map(
      (element) => element.closest('[id]')?.id,
    )
    expect(ids).toEqual(['table-b7', 'table-b7-2'])
    const blocks = Array.from(container.querySelectorAll('[data-block-id]')).map(
      (element) => element.id,
    )
    expect(blocks).toEqual(['block-b7', 'block-b7-2'])
    // And the address a citation carries is the one that still finds its block.
    expect(container.querySelector('#block-b7')).not.toBeNull()
  })

  it('highlights the query without dropping the surrounding text', () => {
    render(<DocumentView blocks={BLOCKS} query="30" />)

    const marks = screen.getAllByText('30', { selector: 'mark' })
    expect(marks.length).toBeGreaterThan(0)
    expect(screen.getByText(/календарных дней/)).toBeInTheDocument()
  })

  it('offers a note too long to print instead of printing it', () => {
    const long = `²⁹ Редакция статьи приведена в соответствии с Законом ${'дата, '.repeat(200)}`
    render(<DocumentView blocks={[{ kind: 'note', text: long, id: 'note-1' }]} query="" />)

    // Closed by default: the page keeps its shape, and the size of what is hidden is
    // printed on the summary, because a disclosure that hides how much it hides is a
    // promise nobody can keep.
    const details = screen.getByText('Примечание').closest('details')
    expect(details).toBeTruthy()
    expect(details).not.toHaveAttribute('open')
    expect(details?.querySelector('summary')?.textContent).toMatch(/знаков|знака/)
  })

  it('opens a long note when the search found something inside it', () => {
    const long = `²⁹ ${'слово '.repeat(200)}искомое`
    render(<DocumentView blocks={[{ kind: 'note', text: long }]} query="искомое" />)

    // A mark inside a closed disclosure is a hit the page cannot show.
    expect(screen.getByText('Примечание').closest('details')).toHaveAttribute('open')
    expect(screen.getAllByText('искомое', { selector: 'mark' }).length).toBeGreaterThan(0)
  })

  it('prints a short note as the page does', () => {
    render(<DocumentView blocks={[{ kind: 'note', text: '¹ Сноска на три слова' }]} query="" />)

    expect(screen.getByText('¹ Сноска на три слова')).toBeInTheDocument()
    expect(screen.queryByText('Примечание')).not.toBeInTheDocument()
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
