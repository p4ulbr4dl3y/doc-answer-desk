// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { TablePreview } from './TablePreview'
import type { TableRow } from '@/lib/document'

function cell(text: string, header = false) {
  return { text, colspan: 1, rowspan: 1, header }
}

function row(cells: TableRow['cells'], header = false): TableRow {
  return { cells, header }
}

const ROWS: TableRow[] = [
  row([cell('№', true), cell('Продукт', true)], true),
  row([cell('1'), cell('Сыр')]),
  row([cell('2'), cell('Молоко')]),
  row([cell('3'), cell('Кефир')]),
  row([cell('4'), cell('Творог')]),
  row([cell('5'), cell('Сметана')]),
  row([cell('Итого'), cell('15')]),
]

/** jsdom lays nothing out: the box's two widths are stubbed, as `useMoreBelow` tests do. */
function stubWidths(scrollWidth: number, clientWidth: number) {
  vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(scrollWidth)
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(clientWidth)
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('TablePreview', () => {
  it('draws the header as column headers', () => {
    render(<TablePreview rows={ROWS} />)
    expect(screen.getAllByRole('columnheader')).toHaveLength(2)
  })

  it('right-aligns numbers', () => {
    render(<TablePreview rows={ROWS} />)
    expect(screen.getByText('1').closest('[role="cell"]')?.className).toContain('text-right')
  })

  it('marks a total row', () => {
    // The row is the last of six body rows, so the cut has to be told to keep it: this test
    // is about the mark a total row carries, not about where the preview stops.
    render(<TablePreview rows={ROWS} max={6} />)
    expect(screen.getByText('Итого').closest('[role="cell"]')?.className).toContain('border-t-2')
  })

  it('shows five body rows by default, not six', () => {
    // ADR-0118 cuts the preview at five body rows: at six the fragment stops being a
    // fragment and starts being the table. The sixth row is named, not drawn.
    render(<TablePreview rows={ROWS} />)
    expect(screen.getByText('Сметана')).toBeInTheDocument()
    expect(screen.queryByText('Итого')).toBeNull()
    expect(screen.getByText('ещё 1 строка')).toBeInTheDocument()
  })

  it('cuts the body at max and names the rest', () => {
    render(<TablePreview rows={ROWS} max={2} />)
    expect(screen.getByText('Сыр')).toBeInTheDocument()
    expect(screen.getByText('Молоко')).toBeInTheDocument()
    expect(screen.queryByText('Кефир')).toBeNull()
    expect(screen.getByText('ещё 4 строки')).toBeInTheDocument()
  })

  it('highlights the query inside a cell', () => {
    const { container } = render(<TablePreview rows={ROWS} query="Сыр" />)
    expect(container.querySelector('mark[data-hit="true"]')).not.toBeNull()
  })

  it('draws the grid while it fits, and says so', () => {
    stubWidths(554, 554)
    const { container } = render(<TablePreview rows={ROWS} />)
    expect(screen.getByRole('table')).toBeInTheDocument()
    expect(container.querySelector('dl')).toBeNull()
    expect(container.querySelector('[data-mode]')?.getAttribute('data-mode')).toBe('grid')
  })

  it('turns the same four columns into records when the box is too narrow', async () => {
    // ADR-0118: one card per row, the heading as the name — never one card per cell.
    stubWidths(322, 304)
    const { container } = render(<TablePreview rows={ROWS} />)
    await vi.waitFor(() => {
      expect(container.querySelector('[data-mode]')?.getAttribute('data-mode')).toBe('pairs')
    })
    expect(screen.queryByRole('table')).toBeNull()
    const list = container.querySelector('dl')
    // Five records for the five body rows the cut kept — not ten for ten cells.
    expect(list?.children).toHaveLength(5)
    // The heading names every record's first value: five rows, five names.
    expect(screen.getAllByText('Продукт')).toHaveLength(5)
  })

  it('spends no line of a phone screen on a cell that is blank', async () => {
    // A real estimate: eight columns, a row where four of them were not counted. Drawn as
    // records, the four blanks would be four lines reading `Цена —`, `Сумма —` — the absence
    // of a value taking as much room as the value would.
    const estimate: TableRow[] = [
      row(
        ['№', 'Работа', 'Ед.', 'Кол-во', 'Цена', 'Сумма', 'НДС', 'Итого'].map((text) =>
          cell(text, true),
        ),
        true,
      ),
      row(['2', 'Устройство стяжки', 'м²', '128', '', '', '', ''].map((text) => cell(text))),
    ]
    stubWidths(600, 304)
    const { container } = render(<TablePreview rows={estimate} />)
    await vi.waitFor(() => {
      expect(container.querySelector('[data-mode]')?.getAttribute('data-mode')).toBe('pairs')
    })
    const names = Array.from(container.querySelectorAll('dt')).map((node) => node.textContent)
    expect(names).toEqual(['№', 'Работа', 'Ед.', 'Кол-во'])
  })

  it('survives a table that arrives empty and then has rows', () => {
    // The measurement hook must be called on every render: an early return before it made
    // the hook order depend on whether the data had landed yet (eslint, rules-of-hooks).
    stubWidths(554, 554)
    const { container, rerender } = render(<TablePreview rows={[]} />)
    expect(container.querySelector('[data-mode]')).toBeNull()
    rerender(<TablePreview rows={ROWS} />)
    expect(screen.getByRole('table')).toBeInTheDocument()
  })

  it('tells a sighted reader this is a fragment', () => {
    // И5: a window from the tail of a table must not look like the whole table.
    render(<TablePreview rows={ROWS} index={5} total={12} />)
    expect(screen.getByText('строка 6 из 12')).toBeInTheDocument()
  })

  it('says there is no heading on screen, not only in aria-label', () => {
    // Without a heading the reader sees two unnamed values and no reason why they have no names.
    const body = [row([cell('Сыр'), cell('228')]), row([cell('Молоко'), cell('96')])]
    render(<TablePreview rows={body} />)
    expect(screen.getByText('без заголовков')).toBeInTheDocument()
  })

  it('leaves a table shown whole, heading included, unlabelled', () => {
    // A note under every ordinary preview would be noise: that is not a fragment.
    // `ROWS` has more body rows than `max`, so the «ещё N строк» line is there — the test
    // must look for the fragment note itself, not for the word «строк», which that line
    // legitimately contains.
    render(<TablePreview rows={ROWS} />)
    expect(screen.queryByText(/^строка \d+ из \d+$/)).toBeNull()
    expect(screen.queryByText('без заголовков')).toBeNull()
  })

  it('stretches a single-column table to fill its container cleanly', () => {
    const single: TableRow[] = [row([cell('Раздел', true)], true), row([cell('Пункт первый')])]
    const { container } = render(<TablePreview rows={single} />)
    const grid = container.querySelector('[role="table"]') as HTMLElement
    expect(grid.style.gridTemplateColumns).toBe('minmax(min-content, 1fr)')
    expect(grid.className).not.toContain('border-rule-strong')
  })

  it('never uses syllable hyphenation inside preview pairs', async () => {
    stubWidths(720, 554)
    const { container } = render(<TablePreview rows={ROWS} />)
    await vi.waitFor(() => {
      expect(container.querySelector('[data-mode]')?.getAttribute('data-mode')).toBe('pairs')
    })
    for (const dd of Array.from(container.querySelectorAll('dd'))) {
      expect(dd.className).not.toContain('hyphens-auto')
    }
  })
})
