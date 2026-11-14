import { describe, expect, it } from 'vitest'

import { spreadGrid } from './table'
import { columnSlice, rowSlice, windowSlice } from './table-slice'

/** The grid as the exporters see it: the merge already repeated (ADR-0105). */
function grid(rows: Parameters<typeof spreadGrid>[0]): string[][] {
  return spreadGrid(rows)
}

const TABLE = grid([
  { cells: [{ text: 'Наименование' }, { text: 'Сумма' }] },
  { cells: [{ text: 'Аренда' }, { text: '120 000' }] },
  { cells: [{ text: 'Охрана' }, { text: '45 700' }] },
])

describe('rowSlice', () => {
  it('carries the names of the columns over the row', () => {
    // A bare "120 000" in a note is a number nobody can name a week later.
    expect(rowSlice(TABLE, 1, true)).toBe('Наименование\tСумма\nАренда\t120 000')
  })

  it('takes the row alone when the table has no heading row', () => {
    expect(rowSlice(TABLE, 1, false)).toBe('Аренда\t120 000')
  })

  it('keeps the name a merged group stands under', () => {
    // The label was printed once, over the top of the group: the row that leaves the table
    // still says which group it belongs to.
    const grouped = grid([
      { cells: [{ text: 'Раздел 1', rowspan: 2 }, { text: 'Сумма' }] },
      { cells: [{ text: '100' }] },
    ])

    expect(rowSlice(grouped, 1, false)).toBe('Раздел 1\t100')
  })
})

describe('columnSlice', () => {
  it('carries the heading over the values, one per line', () => {
    expect(columnSlice(TABLE, 1, true)).toBe('Сумма\n120 000\n45 700')
  })

  it('stays on one column when a row is ragged', () => {
    const ragged = grid([{ cells: [{ text: 'A' }] }])

    expect(columnSlice(ragged, 1, false)).toBe('')
  })

  it('leaves no heading line when the table has no heading row', () => {
    // The first row is a row of the table, not a name for the column: it goes with the rest.
    expect(columnSlice(TABLE, 0, false)).toBe('Наименование\nАренда\nОхрана')
  })
})

describe('windowSlice', () => {
  const window = {
    header: ['Период', 'Сумма, руб.'],
    rows: [
      ['Январь 2026', '96 400'],
      ['Февраль 2026', '96 400'],
    ],
  }

  it('puts the headings first, then the rows, one tab between columns', () => {
    // A spreadsheet reads a tab as a column boundary, so a paste lands as a table and not
    // as one cell of text with dots in it (ADR-0118).
    expect(windowSlice(window)).toBe(
      'Период\tСумма, руб.\nЯнварь 2026\t96 400\nФевраль 2026\t96 400',
    )
  })

  it('copies rows without names when the window came from the tail of a table', () => {
    // ADR-0118 asks for the names from `table_head`, and the wire has no `table_head`: the
    // window carries only the heading the table printed. The limit is recorded, not faked.
    expect(windowSlice({ header: [], rows: [['Январь', '96 400']] })).toBe('Январь\t96 400')
  })

  it('keeps an empty cell as an empty field, not as a missing one', () => {
    // Dropping it would move `228` under `Кол-во` when the row is pasted (И3).
    expect(windowSlice({ header: ['Товар', '', 'Сумма'], rows: [['Сыр', '', '228']] })).toBe(
      'Товар\t\tСумма\nСыр\t\t228',
    )
  })

  it('drops a row that says nothing rather than pasting a blank line', () => {
    expect(windowSlice({ header: ['А'], rows: [['1'], ['', '  '], ['2']] })).toBe('А\n1\n2')
  })

  it('is empty when the window is empty', () => {
    expect(windowSlice({ header: [], rows: [] })).toBe('')
  })
})
