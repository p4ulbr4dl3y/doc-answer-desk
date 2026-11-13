import { describe, expect, it } from 'vitest'

import { aimName, arrowKey, cellAt, moveAim } from './table-pick'

/** Two rows under a header whose first cell spans two columns. */
const ROWS = [
  {
    header: true,
    cells: [
      { text: 'Показатель', colspan: 2, header: true },
      { text: 'Сумма', colspan: 1, header: true },
      { text: '2025', colspan: 1, header: true },
    ],
  },
  {
    header: false,
    cells: [
      { text: 'Аренда', colspan: 1 },
      { text: '120 000', colspan: 1 },
      { text: '120 000', colspan: 1 },
    ],
  },
  {
    header: false,
    cells: [
      { text: 'Свет', colspan: 1 },
      { text: '3 000', colspan: 1 },
      { text: '—', colspan: 1 },
    ],
  },
]
// Column starts of ROWS: the merged header owns 0 and 1, so its third cell is column 2.
const COLUMNS = [
  [0, 2, 3],
  [0, 1, 2],
  [0, 1, 2],
]

describe('moveAim', () => {
  it('steps across a row and stops at its edges', () => {
    const right = moveAim(ROWS, COLUMNS, { row: 0, cell: 0 }, 'right')
    expect(right).toEqual({ row: 0, cell: 1 })
    expect(moveAim(ROWS, COLUMNS, right, 'right')).toEqual({ row: 0, cell: 2 })
    // The edge holds: right at the last column must not fall into the next row, because the
    // reader asked to move across, not down.
    expect(moveAim(ROWS, COLUMNS, { row: 0, cell: 3 }, 'right')).toEqual({ row: 0, cell: 3 })
    expect(moveAim(ROWS, COLUMNS, { row: 0, cell: 0 }, 'left')).toEqual({ row: 0, cell: 0 })
  })

  it('keeps the column when it steps down, even under a merged header', () => {
    // The merged header covers grid columns 0-1, so stepping down from it lands on the cell
    // that covers column 0 - not on the cell with the same index in a shorter row.
    expect(moveAim(ROWS, COLUMNS, { row: 0, cell: 0 }, 'down')).toEqual({ row: 1, cell: 0 })
    // Up from column 1 lands on the header cell that covers column 1 - the merged one.
    expect(moveAim(ROWS, COLUMNS, { row: 1, cell: 1 }, 'up')).toEqual({ row: 0, cell: 0 })
    expect(moveAim(ROWS, COLUMNS, { row: 0, cell: 3 }, 'down')).toEqual({ row: 1, cell: 2 })
  })

  it('stays put at the first and last row', () => {
    expect(moveAim(ROWS, COLUMNS, { row: 0, cell: 0 }, 'up')).toEqual({ row: 0, cell: 0 })
    expect(moveAim(ROWS, COLUMNS, { row: 2, cell: 0 }, 'down')).toEqual({ row: 2, cell: 0 })
  })
})

describe('cellAt', () => {
  it('finds the cell that covers a grid column, not the cell with that index', () => {
    // Row 1 starts at columns 0, 1, 2: asking for column 1 is cell 1.
    expect(cellAt([[], [0, 1, 2]], 1, 1)).toBe(1)
    // A row that starts at 1 because a rowspan above owns column 0: column 0 is nearest to
    // its first cell, and nothing crashes on a column the row does not have.
    expect(cellAt([[1, 2]], 0, 0)).toBe(0)
    expect(cellAt([], 0, 3)).toBe(0)
  })
})

describe('aimName', () => {
  it('names the cell by its column heading and its row on the screen', () => {
    expect(aimName(ROWS, COLUMNS, { row: 0, cell: 2 }, 1)).toBe('«Сумма», строка 2')
    expect(aimName(ROWS, COLUMNS, { row: 1, cell: 2 }, 1)).toBe('«Сумма», строка 3')
    expect(aimName(ROWS, COLUMNS, { row: 1, cell: 0 }, 1)).toBe('«Показатель», строка 3')
  })

  it('names a column by its narrow title when the header has two levels', () => {
    // "Показатель" spans three columns over "2025 | 2026 | 2027": the cell under the last
    // one is named by the year, not by the word over all three.
    const rows = [
      {
        header: true,
        cells: [{ text: 'Показатель', colspan: 3, header: true }],
      },
      {
        header: true,
        cells: [
          { text: '2025', colspan: 1, header: true },
          { text: '2026', colspan: 1, header: true },
          { text: '2027', colspan: 1, header: true },
        ],
      },
      { header: false, cells: [{ text: 'Выручка', colspan: 3 }] },
    ]
    const columns = [[0], [0, 1, 2], [0, 1, 2]]

    expect(aimName(rows, columns, { row: 0, cell: 0 }, 2)).toBe('«2025», строка 3')
  })

  it('falls back to a plain name when the table has no header', () => {
    expect(aimName([{ cells: [{ text: 'x', colspan: 1 }] }], [[0]], { row: 0, cell: 0 }, 0)).toBe(
      'ячейка, строка 1',
    )
  })
})

describe('arrowKey', () => {
  it('owns the four arrows and nothing else', () => {
    expect(arrowKey('ArrowUp')).toBe('up')
    expect(arrowKey('ArrowDown')).toBe('down')
    expect(arrowKey('ArrowLeft')).toBe('left')
    expect(arrowKey('ArrowRight')).toBe('right')
  })

  it('leaves Escape and every other key to the page', () => {
    // Escape is the way out of the mode, and a key the table does not own must travel: a
    // table that swallows Tab swallows the reader's way out of the document.
    expect(arrowKey('Escape')).toBeUndefined()
    expect(arrowKey('Tab')).toBeUndefined()
    expect(arrowKey('a')).toBeUndefined()
  })
})
