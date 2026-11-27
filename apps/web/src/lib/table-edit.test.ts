import { describe, expect, it } from 'vitest'

import type { PageTable } from '@/api/types'
import type { TableRow } from './page-table'
import {
  addColumn,
  addRow,
  blankRow,
  editRows,
  removeColumn,
  removeRow,
  setCell,
  tableProblem,
  toTable,
  toggleHeader,
} from './table-edit'

function row(texts: readonly string[], header = false): TableRow {
  return {
    header,
    cells: texts.map((text) => ({ text, colspan: 1, rowspan: 1, header })),
  }
}

const TABLE: TableRow[] = [row(['Наименование', 'Сумма'], true), row(['Аренда', '120 000'])]

/** The rows as the server stores them: `header` is a fact of the cells, not of the row. */
function stored(rows: readonly TableRow[]): PageTable {
  return {
    has_header: false,
    column_aligns: [],
    column_kinds: [],
    total_rows: [],
    rows: rows.map((line) => ({
      cells: line.cells.map((cell) => ({
        text: cell.text,
        colspan: cell.colspan,
        rowspan: cell.rowspan,
        header: cell.header,
        numeric: cell.numeric ?? false,
      })),
    })),
  }
}

describe('editRows', () => {
  it('reads the stored table without dropping a row', () => {
    // The reader's table drops a row of nothing (`pageTable`); the editor must not: a row
    // that is there is a row the person can fill in.
    expect(editRows(stored([...TABLE, row(['', ''])])).length).toBe(3)
  })

  it('gives nothing for a block that carries no table', () => {
    expect(editRows(undefined)).toEqual([])
  })

  it('round-trips a table through the wire shape', () => {
    expect(toTable(editRows(stored(TABLE)))).toEqual(stored(TABLE))
  })
})

describe('setCell', () => {
  it('writes one cell and leaves the rest of the table alone', () => {
    const next = setCell(TABLE, 1, 1, '150 000')

    expect(next[1]?.cells[1]?.text).toBe('150 000')
    expect(next[0]).toEqual(TABLE[0])
    expect(TABLE[1]?.cells[1]?.text).toBe('120 000')
  })
})

describe('addRow', () => {
  it('adds an empty row under the one the reader pointed at, as wide as it', () => {
    const next = addRow(TABLE, 0)

    expect(next.length).toBe(3)
    expect(next[1]?.cells.map((cell) => cell.text)).toEqual(['', ''])
    expect(next[2]?.cells[1]?.text).toBe('120 000')
  })

  it('adds the first row to a table that has none', () => {
    expect(addRow([], 0).length).toBe(1)
  })
})

describe('removeRow', () => {
  it('drops the row the reader pointed at', () => {
    expect(removeRow(TABLE, 0).map((line) => line.cells[0]?.text)).toEqual(['Аренда'])
  })

  it('shortens a span that covered the row', () => {
    // Leaving the span alone would draw a cell reaching over a row that is no longer there,
    // and the phantom row would come back as soon as the table was read again.
    const rows: TableRow[] = [
      { header: false, cells: [{ text: 'Раздел', colspan: 1, rowspan: 3, header: false }] },
      row(['Аренда']),
      row(['Охрана']),
    ]

    expect(removeRow(rows, 1)[0]?.cells[0]?.rowspan).toBe(2)
  })

  it('refuses to leave the table without rows', () => {
    expect(removeRow([row(['одна'])], 0).length).toBe(1)
  })
})

describe('addColumn', () => {
  it('adds a cell to every row, beside the one the reader pointed at', () => {
    const next = addColumn(TABLE, 0)

    expect(next[0]?.cells.map((cell) => cell.text)).toEqual(['Наименование', '', 'Сумма'])
    expect(next[1]?.cells.length).toBe(3)
  })

  it('stands beside a merge rather than inside it', () => {
    const merged: TableRow[] = [
      { header: false, cells: [{ text: 'Блок', colspan: 2, rowspan: 1, header: false }] },
    ]

    expect(addColumn(merged, 0)[0]?.cells.map((cell) => [cell.text, cell.colspan])).toEqual([
      ['Блок', 2],
      ['', 1],
    ])
  })
})

describe('removeColumn', () => {
  it('drops the column and shortens a span over it', () => {
    const rows: TableRow[] = [
      { header: false, cells: [{ text: 'Блок', colspan: 2, rowspan: 1, header: false }] },
      row(['а', 'б']),
    ]
    const next = removeColumn(rows, 0)

    expect(next[0]?.cells[0]?.colspan).toBe(1)
    expect(next[1]?.cells.map((cell) => cell.text)).toEqual(['б'])
  })

  it('refuses to leave the table without columns', () => {
    const oneColumn = [row(['Наименование'], true), row(['Аренда'])]

    expect(removeColumn(oneColumn, 0)).toEqual(oneColumn)
  })
})

describe('toggleHeader', () => {
  it('flags the first row and unflags it again', () => {
    const plain: TableRow[] = TABLE.map((line) => ({
      header: false,
      cells: line.cells.map((cell) => ({ ...cell, header: false })),
    }))

    const on = toggleHeader(plain)
    expect(on[0]?.cells.every((cell) => cell.header)).toBe(true)
    expect(on[1]?.cells.every((cell) => cell.header)).toBe(false)

    expect(toggleHeader(on)[0]?.cells.every((cell) => cell.header)).toBe(false)
  })
})

describe('tableProblem', () => {
  it('says nothing about a table that can be read back', () => {
    expect(tableProblem(TABLE)).toBeNull()
    // A row the reader has not filled in yet is a legitimate state, not a fault.
    expect(tableProblem([...TABLE, blankRow()])).toBeNull()
  })

  it('refuses a table the server would read as text', () => {
    // The server rebuilds the block's tables by parsing its markup, so an empty table is a
    // block that comes back as prose - silently. The grid says it before the save does.
    expect(tableProblem([])).toContain('не осталось строк')
    expect(tableProblem([blankRow()])).toContain('пуста')
  })
})
