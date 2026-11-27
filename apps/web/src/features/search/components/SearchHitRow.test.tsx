// @vitest-environment jsdom
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { SearchHit } from '@/api/types'

import { SearchHitRow } from './SearchHitRow'

const copyText = vi.hoisted(() => vi.fn(async () => true))
vi.mock('@/lib/clipboard', () => ({ copyText }))

const to = vi.hoisted(() => ({ search: undefined as Record<string, unknown> | undefined }))

vi.mock('@tanstack/react-router', () => ({
  Link: ({
    children,
    search,
    ...rest
  }: {
    children: React.ReactNode
    search?: Record<string, unknown>
  }) => {
    to.search = search
    return <a {...rest}>{children}</a>
  },
}))

function hit(overrides: Partial<SearchHit> = {}): SearchHit {
  return {
    chunk_id: 'c1',
    document_id: 'doc1',
    file_label: '',
    page_from: 2,
    page_to: 2,
    score: 1,
    score_kind: 'cosine',
    source: '',
    text: 'Оплата вносится до 5-го числа',
    text_plain: 'Оплата вносится до 5-го числа',
    snippet: 'Оплата вносится до 5-го числа',
    snippet_plain: 'Оплата вносится до 5-го числа',
    block_ids: ['b7'],
    matched: true,
    table: false,
    highlight_terms: [],
    snippet_highlights: [],
    ...overrides,
  }
}

const DOC = { name: 'Договор', pages: 6, file: 'dogovor.pdf' }

describe('SearchHitRow', () => {
  it('opens the page on the passage the row quotes', () => {
    render(<SearchHitRow hit={hit()} document={DOC} file={undefined} query="оплата" />)

    // The row is a list item; the link inside it carries the address.
    expect(screen.getByTitle('Договор')).toBeInTheDocument()
    // The address is the one a citation opens: the page marks the blocks (ADR-0096).
    expect(to.search).toMatchObject({ page_from: 2, page_to: 2, blocks: ['b7'] })
  })

  it('marks the words the server matched', () => {
    render(<SearchHitRow hit={hit()} document={DOC} file={undefined} query="оплата" />)

    expect(screen.getAllByText('Оплата')[0]?.tagName).toBe('MARK')
  })

  it('marks nothing in a row the server filed as a near-miss', () => {
    // A row under «ближайшее по смыслу» shares no word with the query; lighting a
    // coincidental stem there would undo the boundary the list just drew.
    render(
      <SearchHitRow
        hit={hit({ matched: false, snippet: 'Оплата', snippet_plain: 'Оплата' })}
        document={DOC}
        file={undefined}
        query="оплата"
      />,
    )

    expect(screen.queryAllByText('Оплата').every((node) => node.tagName !== 'MARK')).toBe(true)
  })

  it('prints a page number only when there is a page to choose', () => {
    const { rerender } = render(
      <SearchHitRow hit={hit()} document={DOC} file={undefined} query="оплата" />,
    )
    expect(screen.getByText('стр. 3')).toBeInTheDocument()

    rerender(
      <SearchHitRow
        hit={hit({ page_from: 0, page_to: 0 })}
        document={{ ...DOC, pages: 1 }}
        file={undefined}
        query="оплата"
      />,
    )
    expect(screen.queryByText(/стр\./)).not.toBeInTheDocument()
  })
})

describe('SearchHitRow, on a table', () => {
  it('says the window is a row of a table and not a sentence', () => {
    render(
      <SearchHitRow
        hit={hit({ table: true, snippet_plain: '| Наименование\u00a0·\u00a0Арендная плата' })}
        document={DOC}
        file={undefined}
        query="арендная"
      />,
    )

    expect(screen.getByText('Строка таблицы')).toBeInTheDocument()
  })

  it('says nothing of the kind about prose', () => {
    render(<SearchHitRow hit={hit()} document={DOC} file={undefined} query="оплата" />)

    expect(screen.queryByText('Строка таблицы')).not.toBeInTheDocument()
  })
})

describe('SearchHitRow, with a window of table rows on the wire', () => {
  const WINDOW = {
    has_header: true,
    header: ['Период', 'Сумма, руб.', 'Срок оплаты'],
    rows: [
      ['Январь 2026', '96 400', '05.02.2026'],
      ['Февраль 2026', '96 400', '05.03.2026'],
    ],
    column_aligns: [] as ('left' | 'right')[],
    column_kinds: [] as ('hug' | 'flow')[],
    numeric_cells: [] as boolean[][],
    total_rows: [] as number[],
    slack_column: null,
    index: 0,
    total: 12,
  }
  const ROWS_TEXT =
    '| Период\u00a0·\u00a0Сумма, руб.\u00a0·\u00a0Срок оплаты\n' +
    '| Январь 2026\u00a0·\u00a096 400\u00a0·\u00a005.02.2026\n' +
    '| Февраль 2026\u00a0·\u00a096 400\u00a0·\u00a005.03.2026'

  it('draws the rows as a grid instead of a paragraph of dividers', () => {
    render(
      <SearchHitRow
        hit={hit({ table: true, snippet_plain: ROWS_TEXT, table_row: WINDOW })}
        document={DOC}
        file={undefined}
        query="февраль"
      />,
    )

    const table = screen.getByRole('table')
    // The heading is the grid's first row: a number under nothing is the defect this fixes.
    expect(within(table).getByText('Сумма, руб.')).toBeInTheDocument()
    // The matched word is marked inside the cell, so the cell's text is in two nodes: the
    // visible sentence is what a reader reads, and the mark is how the product marks a hit.
    expect(within(table).getByText('Февраль')).toBeInTheDocument()
    expect(table.textContent).toContain('2026')
    // No line of `| …` is printed beside it: the same evidence twice is worse than once.
    expect(screen.queryByText(/^\|\s/u)).toBeNull()
  })

  it('keeps the prose that stood around the table', () => {
    // A window can hold the heading above the table and the sentence after it; only the
    // rows belong to the grid.
    const mixed =
      'Арендная плата по договору\n' +
      '| Период\u00a0·\u00a0Сумма\n' +
      '| Январь\u00a0·\u00a096 400\n' +
      'Оплата до 5-го числа'
    render(
      <SearchHitRow
        hit={hit({ table: true, snippet_plain: mixed, table_row: WINDOW })}
        document={DOC}
        file={undefined}
        query=""
      />,
    )

    // The two prose lines stay, and the `| ` rows between them are gone. `textContent`
    // because `pre-line` keeps a newline between the lines, so they are separate nodes.
    const prose = screen.getByText(
      (_, node) =>
        node?.tagName === 'P' &&
        (node.textContent ?? '').includes('Арендная плата по договору') === true,
    )
    expect(prose.textContent).toContain('Оплата до 5-го числа')
    expect(prose.textContent).not.toContain('| ')
  })

  it('keeps the old text exactly when the server sent no window', () => {
    // An old server, prose, or a table the parser did not split: `table_row` is null and
    // the row must look the way it looked before this change.
    render(
      <SearchHitRow
        hit={hit({ table: true, snippet_plain: ROWS_TEXT, table_row: null })}
        document={DOC}
        file={undefined}
        query=""
      />,
    )

    expect(screen.queryByRole('table')).toBeNull()
    expect(screen.getByText(/Срок оплаты/u)).toBeInTheDocument()
  })

  it('offers one copy that gives the same TSV the dock gives', async () => {
    // ADR-0118: one button, one format. The row and the dock show the same window, and a
    // reader who copies it from either place must get columns in a spreadsheet.
    copyText.mockClear()
    render(
      <SearchHitRow
        hit={hit({ table: true, snippet_plain: ROWS_TEXT, table_row: WINDOW })}
        document={DOC}
        file={undefined}
        query=""
      />,
    )

    await userEvent.click(screen.getByRole('button', { name: /Скопировать строки таблицы/ }))

    expect(copyText).toHaveBeenCalledWith(
      'Период\tСумма, руб.\tСрок оплаты\n' +
        'Январь 2026\t96 400\t05.02.2026\n' +
        'Февраль 2026\t96 400\t05.03.2026',
    )
  })

  it('offers no copy for a window that has no rows to give', () => {
    // Prose, an old server, a table the parser did not split: nothing to paste as columns.
    render(<SearchHitRow hit={hit({ table_row: null })} document={DOC} file={undefined} query="" />)

    expect(screen.queryByRole('button', { name: /Скопировать/ })).toBeNull()
  })

  it('does not open the document when the click ended a selection', async () => {
    // The reader dragged across the fragment to copy a phrase: the button coming up arrives
    // as a click on the link, and navigating away would throw the selection out (the plan's
    // prototype).
    const spy = vi.spyOn(window, 'getSelection').mockReturnValue({
      isCollapsed: false,
      toString: () => 'Оплата вносится',
    } as Selection)
    render(<SearchHitRow hit={hit()} document={DOC} file={undefined} query="" />)

    const link = screen.getByTitle('Договор')
    const event = new MouseEvent('click', { bubbles: true, cancelable: true })
    link.dispatchEvent(event)

    expect(event.defaultPrevented).toBe(true)
    spy.mockRestore()
  })

  it('opens the document on an ordinary click with nothing selected', async () => {
    const spy = vi.spyOn(window, 'getSelection').mockReturnValue({
      isCollapsed: true,
      toString: () => '',
    } as Selection)
    render(<SearchHitRow hit={hit()} document={DOC} file={undefined} query="" />)

    const link = screen.getByTitle('Договор')
    const event = new MouseEvent('click', { bubbles: true, cancelable: true })
    link.dispatchEvent(event)

    expect(event.defaultPrevented).toBe(false)
    spy.mockRestore()
  })

  it('keeps the fragment text above the link cover', () => {
    // The link's `::after` stretches over the whole row and takes the pointer; without lifting
    // the text a drag would start a navigation instead of a selection.
    const { container } = render(
      <SearchHitRow hit={hit()} document={DOC} file={undefined} query="" />,
    )

    const paragraph = container.querySelector('p.prose-text')
    expect(paragraph?.className).toContain('relative')
    expect(paragraph?.className).toContain('z-[1]')
  })
})
