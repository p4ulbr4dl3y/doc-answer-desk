import { describe, expect, it } from 'vitest'

import { hasHeaderRow, isNumericCell, pageTable, scopeOf, splitHeader } from './page-table'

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
      rows: [
        { cells: [cell('', true), cell('2025', true)] },
        { cells: [cell('Выручка'), cell('100')] },
      ],
    })

    expect(splitHeader(rows).header).toBeDefined()
  })
})
