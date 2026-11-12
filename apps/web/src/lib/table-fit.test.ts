import { describe, expect, it } from 'vitest'

import type { TableRow } from './page-table'
import { columnAligns, columnWidth, columnWidths } from './table-fit'

const cell = (text: string, colspan = 1) => ({ text, colspan, rowspan: 1, header: false })

describe('columnWidth', () => {
  it('hugs a column of numbers, dates and short labels', () => {
    expect(columnWidth(['№', '1', '2', '3'])).toBe('auto')
    expect(columnWidth(['Стоимость 1 кг', '228', '43', '56'])).toBe('auto')
    expect(columnWidth(['Итого:', '482'])).toBe('auto')
  })

  it('gives a column with a long word the rest of the table', () => {
    // The product's name was squeezed into a fifth of the table because every column was a
    // fifth of the table, and the name was the only one that needed the room.
    expect(columnWidth(['Продукт', 'Сыр', 'Яблоки', 'Мука'])).toBe('auto')
    expect(columnWidth(['Наименование', 'Молоко пастеризованное'])).toBe('min')
    expect(columnWidth(['Описание', 'электроэнергоснабжение'])).toBe('min')
  })
})

describe('columnWidths', () => {
  it('reads the widths of a table from its cells, not from the number of columns', () => {
    const rows: TableRow[] = [
      {
        header: true,
        cells: [
          { text: '№', colspan: 1, rowspan: 1, header: true },
          { text: 'Продукт', colspan: 1, rowspan: 1, header: true },
          { text: 'Стоимость 1 кг', colspan: 1, rowspan: 1, header: true },
        ],
      },
      { header: false, cells: [cell('1'), cell('Сыр'), cell('228')] },
      {
        header: false,
        cells: [cell('2'), cell('Молоко пастеризованное'), cell('86')],
      },
    ]
    // Column starts of the three rows: the merged header cell above "Продукт" would own
    // two columns, and its text is counted once.
    const starts = [
      [0, 1, 2],
      [0, 1, 2],
      [0, 1, 2],
    ]

    expect(columnWidths(rows, starts, 3)).toEqual(['auto', 'min', 'auto'])
  })

  it('counts a merged heading once, in the first of its columns', () => {
    const rows: TableRow[] = [
      { header: true, cells: [cell('Показатель за 2025 год', 2)] },
      { header: false, cells: [cell('1'), cell('2')] },
    ]

    expect(columnWidths(rows, [[0], [0, 1]], 2)).toEqual(['auto', 'auto'])
  })
})

describe('columnAligns', () => {
  const cell = (text: string, header = false) => ({ text, colspan: 1, rowspan: 1, header })

  it('reads the edge of a column from its values, not from its heading', () => {
    // "Стоимость 1 кг" is not a number - it is the name of a column of numbers - and asking
    // the heading about itself left it at the left edge while its digits stood at the right.
    const rows: TableRow[] = [
      {
        header: true,
        cells: [cell('№', true), cell('Продукт', true), cell('Стоимость 1 кг', true)],
      },
      { header: false, cells: [cell('1'), cell('Сыр'), cell('228')] },
      { header: false, cells: [cell('2'), cell('Молоко'), cell('86')] },
    ]
    const starts = [
      [0, 1, 2],
      [0, 1, 2],
      [0, 1, 2],
    ]

    expect(columnAligns(rows, starts, 3)).toEqual(['right', 'left', 'right'])
  })

  it('moves a column back to the left when a word stands among its numbers', () => {
    const rows: TableRow[] = [
      { header: false, cells: [cell('228'), cell('Сыр')] },
      { header: false, cells: [cell('н/д'), cell('Молоко')] },
    ]

    expect(
      columnAligns(
        rows,
        [
          [0, 1],
          [0, 1],
        ],
        2,
      ),
    ).toEqual(['right', 'left'])
  })

  it('does not align an empty column', () => {
    const rows: TableRow[] = [{ header: false, cells: [cell('')] }]
    expect(columnAligns(rows, [[0]], 1)).toEqual(['left'])
  })
})
