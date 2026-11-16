import { describe, expect, it } from 'vitest'

import {
  hasHeaderRow,
  isNumericCell,
  pageTable,
  scopeOf,
  splitHeader,
  windowRows,
} from './page-table'

const cell = (text: string, header = false) => ({ text, colspan: 1, rowspan: 1, header })

describe('isNumericCell', () => {
  it('reads the money a document actually prints', () => {
    // Counting digits and dots left the commonest cell of a contract aligned to the wrong
    // side of its column: the digits stopped lining up under each other (ADR-0099).
    for (const value of [
      '1 000',
      '12 000,00',
      '120 000 руб.',
      '45 700,50 ₽',
      '1 000 000 тыс. руб.',
      '5 млн руб.',
      '(12 000)',
      '+7 000',
      '−500',
      '12,5%',
      '—',
      'н/д',
      'нет',
    ]) {
      expect(`${value}: ${isNumericCell(value)}`).toBe(`${value}: true`)
    }
  })

  it('leaves words and units of measure to the left edge', () => {
    for (const value of ['Наименование', 'Арендная плата', 'шт.', '2025 год', 'да', '']) {
      expect(`${value}: ${isNumericCell(value)}`).toBe(`${value}: false`)
    }
  })
})

describe('hasHeaderRow', () => {
  it('keeps a header whose row has one empty cell', () => {
    // "every cell of the first row is a th" turned the header off when the corner cell was
    // empty, and the table drew without a single <th> in it.
    const rows = [
      { header: false, cells: [cell('Показатель', true), cell('Значение', true), cell('')] },
      { header: false, cells: [cell('Выручка'), cell('100'), cell('руб.')] },
    ]

    expect(hasHeaderRow(rows)).toBe(true)
  })

  it('reads a two-level header as a header whose second row is still a header', () => {
    // A table with two header rows is a header, not a table without one: the old rule asked
    // "is the row below also flagged" and answered "then there is no header at all".
    const rows = [
      { header: true, cells: [cell('Год', true), cell('Квартал', true)] },
      { header: true, cells: [cell('2025', true), cell('I', true)] },
      { header: false, cells: [cell('100'), cell('20')] },
    ]

    expect(hasHeaderRow(rows)).toBe(true)
  })

  it('is not a header when nothing in the row is flagged', () => {
    const rows = [
      { header: false, cells: [cell('А')] },
      { header: false, cells: [cell('Б')] },
    ]

    expect(hasHeaderRow(rows)).toBe(false)
  })

  it('reads a row of labels over a column of values as the header, flags or no flags', () => {
    // OCR writes `<td>` for every cell it makes, so the смета's `№ | Продукт | Стоимость
    // 1 кг` row arrived unflagged - and the table was drawn without a `<th>`: the labels
    // scrolled away with the rows they named (ADR-0104).
    const rows = [
      { header: false, cells: [cell('№'), cell('Продукт'), cell('Стоимость 1 кг')] },
      { header: false, cells: [cell('1'), cell('Сыр'), cell('228')] },
      { header: false, cells: [cell('2'), cell('Яблоки'), cell('43')] },
    ]

    expect(hasHeaderRow(rows)).toBe(true)
  })

  it('is not a header when the row says a value of its own', () => {
    // `Сыр 228 / Яблоки 43` is a table of two columns, and its first row is one of its rows.
    const rows = [
      { header: false, cells: [cell('Сыр'), cell('228')] },
      { header: false, cells: [cell('Яблоки'), cell('43')] },
    ]

    expect(hasHeaderRow(rows)).toBe(false)
  })

  it('is not a header when no column under it holds a value', () => {
    // A table of names has no values to name: its first row is a row like the others.
    const rows = [
      { header: false, cells: [cell('Сотрудник'), cell('Отдел')] },
      { header: false, cells: [cell('Смирнов'), cell('Аренда')] },
    ]

    expect(hasHeaderRow(rows)).toBe(false)
  })

  it('does not call the corner of a table a header on its own', () => {
    // `Показатель` over words in every column: the first column is labels for its rows, and
    // there is no column of values under the first row (ADR-0099).
    const rows = [
      { header: false, cells: [cell('Показатель'), cell('Комментарий')] },
      { header: false, cells: [cell('Срок'), cell('два года')] },
    ]

    expect(hasHeaderRow(rows)).toBe(false)
  })
})

describe('scopeOf', () => {
  it('says a first-row header labels a column and a first-cell header labels a row', () => {
    expect(scopeOf(cell('Сумма', true), 0, 1)).toBe('col')
    expect(scopeOf(cell('Показатель', true), 2, 0)).toBe('row')
    expect(scopeOf(cell('5', true), 2, 1)).toBeUndefined()
    expect(scopeOf(cell('5'), 0, 0)).toBeUndefined()
  })
})

describe('pageTable', () => {
  it('keeps an empty first cell out of the way of the header', () => {
    const rows = pageTable({
      has_header: true,
      column_aligns: [],
      column_kinds: [],
      total_rows: [],
      slack_column: null,
      rows: [
        {
          cells: [
            { ...cell('', true), numeric: false },
            { ...cell('2025', true), numeric: false },
          ],
        },
        {
          cells: [
            { ...cell('Выручка'), numeric: false },
            { ...cell('100'), numeric: true },
          ],
        },
      ],
    })

    expect(splitHeader(rows).header).toBeDefined()
  })
})

describe('windowRows', () => {
  it('makes the heading the first row and flags it as one', () => {
    // A grid without the flag prints numbers under nothing: `hasHeaderRow` reads it.
    const rows = windowRows({ header: ['Период', 'Сумма'], rows: [['Январь', '96 400']] })
    expect(rows).toHaveLength(2)
    expect(rows[0]?.header).toBe(true)
    expect(rows[0]?.cells.map((cell) => cell.text)).toEqual(['Период', 'Сумма'])
    expect(rows[1]?.header).toBe(false)
  })

  it('draws no heading when the window came from the tail of a table', () => {
    const rows = windowRows({ header: [], rows: [['Январь', '96 400']] })
    expect(rows).toHaveLength(1)
    expect(rows[0]?.header).toBe(false)
  })

  it('keeps an empty cell in the middle of a row', () => {
    // Dropping it would move `228` under `Кол-во` (И3 of the audit).
    const rows = windowRows({ header: ['Товар', '', 'Сумма'], rows: [['Сыр', '', '228']] })
    expect(rows[1]?.cells.map((cell) => cell.text)).toEqual(['Сыр', '', '228'])
  })

  it('drops a row that says nothing at all', () => {
    const rows = windowRows({ header: ['Товар'], rows: [['Сыр'], ['', '  ']] })
    expect(rows).toHaveLength(2)
  })

  it('is not a table when the window has no rows', () => {
    expect(windowRows({ header: ['Период'], rows: [] })).toHaveLength(1)
    expect(windowRows({ header: [], rows: [] })).toHaveLength(0)
  })
})
