// @vitest-environment jsdom
import { render, screen, waitFor } from '@testing-library/react'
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
  it('offers the two files a spreadsheet reads, without a second copy of the table', async () => {
    render(<DocumentTable rows={ROWS} query="" />)

    await userEvent.click(screen.getByRole('button', { name: 'Действия с таблицей' }))

    expect(screen.queryByRole('menuitem', { name: 'Как текст' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Markdown' })).not.toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'CSV' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Excel' })).toBeInTheDocument()
    expect(screen.getByText('Скачать')).toBeInTheDocument()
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
    await userEvent.click(screen.getByRole('menuitem', { name: 'Excel' }))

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

  it('opens the row a search landed in instead of keeping it behind the cut', async () => {
    // The find bar counted a hit in row 26 of a table showing seven rows, marked it, and
    // left the reader with "Показано 7 из 31" and no way to see the mark.
    Element.prototype.scrollIntoView = vi.fn()
    const rows = [HEAD, ...body(...Array.from({ length: 12 }, (_, i) => String(i + 1)))]
    render(<DocumentTable rows={rows} query="11" anchor="b7" />)

    await waitFor(() => expect(screen.getByText('Все 13 строк на экране')).toBeInTheDocument())
    // The table's own anchor names its rows, so the scroll goes to the right table.
    expect(document.querySelector('[data-row="10"]')).toBeInTheDocument()
    expect(document.getElementById('table-b7')).toBeInTheDocument()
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

describe('DocumentTable, read by its columns', () => {
  it('holds a column of short values on one line, so the browser can measure it', () => {
    // The table is `auto`, and a column of one-word cells is only as wide as its widest
    // word while nothing in it may wrap: "№" stops taking a fifth of the table (ADR-0104).
    render(<DocumentTable rows={[HEAD, ...body('120 000 руб.')]} query="" />)

    const label = document.querySelector('[data-cell="0-0"] span')
    const number = document.querySelector('[data-cell="0-1"] span')
    expect(label?.className).toContain('whitespace-nowrap')
    expect(number?.className).toContain('whitespace-nowrap')
  })

  it('lets a column of prose wrap: a sentence is not a wide word', () => {
    const rows: TableRow[] = [
      HEAD,
      {
        header: false,
        cells: [
          {
            text: 'Аренда нежилого помещения в центре города',
            colspan: 1,
            rowspan: 1,
            header: false,
          },
          { text: '120 000', colspan: 1, rowspan: 1, header: false },
        ],
      },
    ]
    render(<DocumentTable rows={rows} query="" />)

    expect(document.querySelector('[data-cell="0-0"] span')?.className).not.toContain('nowrap')
  })

  it('marks the row where the table is added up, without moving the word', () => {
    // The document prints "Итого:" in whatever cell its layout left free; the viewer says
    // that the table ends and adds up, and leaves the document's own words where they stand.
    const rows: TableRow[] = [
      HEAD,
      ...body('120 000'),
      {
        header: false,
        cells: [
          { text: '', colspan: 1, rowspan: 1, header: false },
          { text: 'Итого:', colspan: 1, rowspan: 1, header: false },
        ],
      },
    ]
    render(<DocumentTable rows={rows} query="" />)

    const cell = screen.getByRole('cell', { name: 'Итого:' })
    expect(cell).toHaveClass('border-t-2', 'font-medium')
    // Every row of the body is named: the pointer needs the row, not the hairline.
    expect(document.querySelector('tbody tr')?.className).toContain('row-track')
  })

  it('does not call a remark a sum', () => {
    const rows: TableRow[] = [
      HEAD,
      {
        header: false,
        cells: [
          { text: 'Выручка', colspan: 1, rowspan: 1, header: false },
          { text: 'Итого не совпало', colspan: 1, rowspan: 1, header: false },
        ],
      },
    ]
    render(<DocumentTable rows={rows} query="" />)

    expect(screen.getByRole('cell', { name: 'Итого не совпало' })).not.toHaveClass('border-t-2')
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
    // The cell uses the same copy feedback as an answer; the sign still copies only the
    // picked value, while the row and column actions keep their different scopes.
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(window, 'isSecureContext', { value: true, configurable: true })
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    render(<DocumentTable rows={[HEAD, ...body('120 000 руб.')]} query="" />)

    await userEvent.click(screen.getAllByRole('cell', { name: 'Выручка' })[0]!)

    const copy = screen.getByRole('button', { name: 'Копировать' })
    expect(copy.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByRole('status')).toHaveTextContent('«Показатель», строка 2')
    expect(document.querySelector('[data-cell="0-0"]')).toHaveClass('outline-marker')
    await userEvent.click(copy)
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('Выручка'))
    expect(screen.getByRole('button', { name: 'Ячейка скопирована' })).toBeInTheDocument()
    expect(screen.getByText('Ячейка скопирована.')).toBeInTheDocument()

    // Moving the pick does not carry the old tick onto a value that was never copied,
    // and the button keeps focus so the arrow keys still belong to the table.
    await userEvent.keyboard('{ArrowRight}')
    const nextCopy = screen.getByRole('button', { name: 'Копировать' })
    expect(nextCopy).toBe(copy)
    expect(nextCopy).toHaveFocus()
    expect(screen.queryByText('Ячейка скопирована.')).not.toBeInTheDocument()
  })

  it('takes the row and the column the picked cell stands in, under their names', async () => {
    // The mode used to take one cell or the whole table: the line a question was about, and
    // the column it was compared down, could only be cut out in another program (ADR-0105).
    const written: string[] = []
    Object.defineProperty(window, 'isSecureContext', { value: true, configurable: true })
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: (text: string) => (written.push(text), Promise.resolve()) },
      configurable: true,
    })

    render(<DocumentTable rows={[HEAD, ...body('120 000 руб.')]} query="" />)
    await userEvent.click(screen.getAllByRole('cell', { name: 'Выручка' })[0]!)

    await userEvent.click(screen.getByRole('button', { name: 'Копировать строку' }))
    await waitFor(() => expect(written).toHaveLength(1))
    expect(written[0]).toBe('Показатель\tСумма\nВыручка\t120 000 руб.')

    await userEvent.click(screen.getByRole('button', { name: 'Копировать столбец' }))
    await waitFor(() => expect(written).toHaveLength(2))
    expect(written[1]).toBe('Показатель\nВыручка')
  })

  it('picks the cell a finger taps, not only the one the arrows reach', async () => {
    render(<DocumentTable rows={[HEAD, ...body('1', '2', '3')]} query="" />)

    await userEvent.click(screen.getAllByRole('cell', { name: 'Выручка' })[0]!)
    await userEvent.click(screen.getByRole('cell', { name: '3' }))

    expect(screen.getByRole('status')).toHaveTextContent('«Сумма», строка 4')
    expect(document.querySelector('[data-cell="2-1"]')).toHaveClass('outline-marker')
  })

  it('walks the cells with the arrow keys and leaves with Escape', async () => {
    // The old mode put a button in the first cell and stopped there: the cell the reader
    // wanted was twenty rows away and unreachable without a mouse.
    render(<DocumentTable rows={[HEAD, ...body('1', '2', '3')]} query="" />)

    await userEvent.click(screen.getAllByRole('cell', { name: 'Выручка' })[0]!)
    // Picking a cell moves focus to the box: the arrows belong to the table immediately.
    expect(screen.getByRole('region', { name: 'Таблица' })).toHaveFocus()

    await userEvent.keyboard('{ArrowDown}')
    expect(screen.getByRole('status')).toHaveTextContent('«Показатель», строка 3')
    await userEvent.keyboard('{ArrowRight}')
    expect(screen.getByRole('status')).toHaveTextContent('«Сумма», строка 3')
    // The last column of the row: "right" at the edge stays put instead of wrapping to the
    // next row, which would move the reader down while they asked to move across.
    await userEvent.keyboard('{ArrowRight}')
    expect(screen.getByRole('status')).toHaveTextContent('«Сумма», строка 3')

    // Focus is already on the table, so Escape needs no Tab first.
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('group', { name: 'Выбор ячейки' })).not.toBeInTheDocument()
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

describe('DocumentTable, a table an OCR engine wrote', () => {
  /** A row as the engine writes it: text, and nothing else said about it. */
  function plain(texts: readonly string[]): TableRow {
    return {
      header: false,
      cells: texts.map((text) => ({ text, colspan: 1, rowspan: 1, header: false })),
    }
  }

  const SMETA: TableRow[] = [
    plain(['№', 'Продукт', 'Стоимость 1 кг', 'Количество кг', 'Всего руб.']),
    plain(['1', 'Сыр', '228', '1', '228']),
    plain(['2', 'Яблоки', '43', '2', '86']),
    plain(['', '', '', 'Итого:', '482']),
  ]

  it('reads the row of labels over values as the heading, so a label stands over its digits', () => {
    // Every cell of this смета is a `<td>`: with the flags alone, the labels were drawn as a
    // row of data - "Стоимость 1 кг" at the left edge of its column while the digits stood at
    // the right, and the labels scrolled away with the rows they name (ADR-0104).
    render(<DocumentTable rows={SMETA} query="" />)

    const cost = screen.getByRole('columnheader', { name: 'Стоимость 1 кг' })
    expect(cost).toHaveAttribute('scope', 'col')
    expect(cost).toHaveClass('text-right', 'tabular-nums')
    expect(screen.getByRole('columnheader', { name: 'Продукт' })).not.toHaveClass('text-right')
    // The heading is in the table's own voice: the interface face, in the table's size.
    expect(cost).toHaveClass('font-sans', 'font-medium')
  })

  it('fills the text it stands in and hands the room it does not need to one column', () => {
    // A table is read as the block of text it stands in: its box is the width of the text,
    // and the surplus goes to the column that says words - a column of digits cannot use a
    // wider box, and spreading the room over five columns is what made the table wider than
    // the paragraph beside it.
    render(<DocumentTable rows={SMETA} query="" />)

    expect(screen.getByRole('region', { name: 'Таблица' }).className).toContain('w-full')
    // "Продукт" takes the room; the digits keep the width of their digits.
    expect(document.querySelector('[data-cell="0-1"]')?.className).not.toContain('w-px')
    expect(document.querySelector('[data-cell="0-2"]')?.className).toContain('w-px')
  })

  it('gives a wide table slack column room and keeps headers free of syllable hyphenation', () => {
    const sales: TableRow[] = [
      plain([
        'П/П',
        'Номенклатура',
        'Количество продаж',
        'Себ-ть',
        'Сумма розничная',
        'Прибыль',
        'Прибыль,%',
        'Оборот,%',
        'Наценка,%',
        'К. об.',
      ]),
      plain([
        '1',
        '(кол-во позиций: 186)',
        '186,000',
        '18 673,00',
        '21 905,10',
        '3 232,10',
        '14,76',
        '100,00',
        '17,31',
        '1,17',
      ]),
    ]
    render(<DocumentTable rows={sales} query="" />)

    const itemHeader = screen.getByRole('columnheader', { name: 'Номенклатура' })
    expect(itemHeader.className).toContain('md:min-w-40')
    expect(itemHeader.querySelector('span')?.className).not.toContain('hyphens-auto')

    const qtyHeader = screen.getByRole('columnheader', { name: 'Количество продаж' })
    expect(qtyHeader.querySelector('span')?.className).not.toContain('hyphens-auto')
  })
})
