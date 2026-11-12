// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { TableRow } from '@/lib/document'
import { toCsv } from '@/lib/table'

import { DocumentTable } from './DocumentTable'

const ROWS: TableRow[] = [
  {
    header: true,
    cells: [
      { text: 'Наименование', colspan: 1, rowspan: 1, header: true },
      { text: 'Сумма', colspan: 1, rowspan: 1, header: true },
    ],
  },
  {
    header: false,
    cells: [
      { text: 'Аренда', colspan: 1, rowspan: 1, header: false },
      { text: '120 000', colspan: 1, rowspan: 1, header: false },
    ],
  },
]

describe('DocumentTable', () => {
  it('offers every format the module can produce, Markdown included', async () => {
    // `toMarkdown` was written and tested with the two exporters beside it and then never
    // reached a reader: an unpromised format is a dead one (ADR-0098).
    render(<DocumentTable rows={ROWS} query="" />)

    await userEvent.click(screen.getByRole('button', { name: 'Действия с таблицей' }))

    expect(screen.getByRole('menuitem', { name: 'Копировать как текст' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Копировать как Markdown' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Скачать CSV' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Скачать Excel' })).toBeInTheDocument()
  })

  it('downloads a workbook, not CSV renamed, when the reader asks for Excel', async () => {
    // The defect the reader reported was a file called .xlsx that Excel opened as one column
    // of text. The download is the place to catch it: the bytes have to be a zip.
    const saved: Blob[] = []
    vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => {
      saved.push(blob as Blob)
      return 'blob:sheet'
    })
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})

    render(<DocumentTable rows={ROWS} query="" />)
    await userEvent.click(screen.getByRole('button', { name: 'Действия с таблицей' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Скачать Excel' }))

    const blob = saved[0]
    expect(blob?.type).toBe('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    // Every zip starts with "PK"; a CSV with an Excel name starts with a BOM.
    const head = new Uint8Array(await blob!.arrayBuffer()).slice(0, 2)
    expect([...head]).toEqual([0x50, 0x4b])
  })

  it('draws the declared header as a header row and numbers as numbers', () => {
    render(<DocumentTable rows={ROWS} query="" />)

    expect(screen.getByRole('columnheader', { name: 'Сумма' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: '120 000' })).toHaveClass('text-right')
  })
})

const HEAD: TableRow = {
  header: true,
  cells: [
    { text: 'Показатель', colspan: 1, rowspan: 1, header: true },
    { text: 'Сумма', colspan: 1, rowspan: 1, header: true },
  ],
}

function body(...values: string[]): TableRow[] {
  return values.map((value) => ({
    header: false,
    cells: [
      { text: 'Выручка', colspan: 1, rowspan: 1, header: false },
      { text: value, colspan: 1, rowspan: 1, header: false },
    ],
  }))
}

describe('DocumentTable, a box with more in it than it shows', () => {
  it('can be scrolled by the keyboard and has a name to announce', () => {
    // A box that scrolls and cannot be reached by Tab is a box a keyboard reader cannot
    // read: the columns past the edge are there and unreachable (ADR-0099).
    render(<DocumentTable rows={[HEAD, ...body('1', '2', '3', '4', '5', '6', '7')]} query="" />)

    const box = screen.getByRole('region', { name: 'Таблица' })
    expect(box).toHaveAttribute('tabindex', '0')
  })

  it('keeps its header in view while the body scrolls', () => {
    render(<DocumentTable rows={[HEAD, ...body('1', '2', '3', '4', '5', '6', '7')]} query="" />)

    const head = document.querySelector('thead')
    expect(head?.className).toContain('sticky')
  })

  it('says how many rows are shown, counting the header the reader sees', () => {
    const rows = [HEAD, ...body('1', '2', '3', '4', '5', '6', '7')]
    render(<DocumentTable rows={rows} query="" />)

    // Six body rows stand and the header is the seventh row on the screen: a count that
    // talks about the data instead of the screen is a promise the reader can disprove.
    expect(screen.getByText('Показано 7 из 8')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Показать ещё 1 строку' })).toBeInTheDocument()
  })
})

describe('DocumentTable, cells', () => {
  it('lines up money with its unit and its dash', () => {
    render(<DocumentTable rows={[HEAD, ...body('120 000 руб.', '45 700,50 ₽', '—')]} query="" />)

    for (const value of ['120 000 руб.', '45 700,50 ₽', '—']) {
      expect(screen.getByRole('cell', { name: value })).toHaveClass('text-right', 'tabular-nums')
    }
  })

  it('lets a reader take one value out of the table', async () => {
    // Copying a cell on a phone used to mean retyping it from a screenshot: the row-level
    // copy gave the whole table or nothing.
    render(<DocumentTable rows={[HEAD, ...body('120 000 руб.')]} query="" />)

    await userEvent.click(screen.getByRole('button', { name: 'Действия с таблицей' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Выбрать ячейку для копирования' }))

    expect(screen.getByRole('button', { name: 'Копировать' })).toBeInTheDocument()
    expect(screen.getByText('Ячейка 1·1')).toBeInTheDocument()
  })

  it('exports a value a spreadsheet reads as a number', () => {
    // OCR writes a non-breaking space inside "120 000": one string to Excel and a column of
    // sums that imports as text and sorts as text.
    const rows: TableRow[] = [
      HEAD,
      {
        header: false,
        cells: [
          { text: 'Аренда', colspan: 1, rowspan: 1, header: false },
          { text: '120\u00a0000', colspan: 1, rowspan: 1, header: false },
        ],
      },
    ]

    expect(toCsv(rows)).toContain('Аренда;120 000')
  })
})

describe('DocumentTable, announced', () => {
  it('names itself by its columns and says when it is cut', () => {
    render(<DocumentTable rows={[HEAD, ...body('1', '2', '3', '4', '5', '6', '7')]} query="" />)

    const name = screen.getByRole('table').querySelector('caption')?.textContent ?? ''
    expect(name).toContain('Показатель, Сумма')
    expect(name).toContain('показаны не все строки')
  })

  it('names a table that has no header by saying so, not by staying silent', () => {
    const rows = body('1')
    render(<DocumentTable rows={rows} query="" />)

    expect(screen.getByRole('table').querySelector('caption')?.textContent).toBe(
      'Таблица: Выручка, 1',
    )
  })
})
