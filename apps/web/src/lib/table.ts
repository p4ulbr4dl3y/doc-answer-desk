/**
 * A table as a rectangle, then as the format a person actually needs.
 *
 * OCR keeps `rowspan`/`colspan`, but Excel's CSV import has no notion of a merged cell: a
 * grid that ignores the spans shifts every following column. Expansion is therefore part
 * of reading the table, not part of one exporter, and every format starts from the same
 * rectangle.
 */

export type ExportCell = {
  text: string
  colspan?: number | undefined
  rowspan?: number | undefined
}

export type ExportRow = { cells: readonly ExportCell[] }

const BOM = '\uFEFF'

function span(value: number | undefined): number {
  if (value === undefined || !Number.isFinite(value)) return 1
  return Math.max(1, Math.trunc(value))
}

/**
 * The table with every merge resolved into an empty slot.
 *
 * A cell that spans several rows or columns owns the whole area, so its text sits in the
 * top-left slot and the rest stay blank. The result is rectangular: every row has the same
 * number of cells, which is what keeps columns aligned in a spreadsheet.
 */
export type Placement = { row: number; col: number; cell: ExportCell }

/** Every cell with the grid slot it starts in: the walk the grid and the columns share. */
export function placements(rows: readonly ExportRow[]): {
  found: Placement[]
  width: number
  height: number
} {
  const found: Placement[] = []
  const occupied = new Set<string>()
  let width = 0
  let height = rows.length

  for (const [rowIndex, row] of rows.entries()) {
    let col = 0
    for (const cell of row.cells) {
      while (occupied.has(`${rowIndex}:${col}`)) col += 1
      const colspan = span(cell.colspan)
      const rowspan = span(cell.rowspan)
      for (let dr = 0; dr < rowspan; dr += 1) {
        for (let dc = 0; dc < colspan; dc += 1) {
          occupied.add(`${rowIndex + dr}:${col + dc}`)
        }
      }
      found.push({ row: rowIndex, col, cell })
      width = Math.max(width, col + colspan)
      height = Math.max(height, rowIndex + rowspan)
      col += colspan
    }
  }
  return { found, width, height }
}

/**
 * The grid column each cell of each row starts in.
 *
 * A cell's position in `row.cells` is not its column: a `colspan` above or beside it takes
 * slots it does not occupy. Alignment and the header's `scope` both need the real column,
 * and both are wrong if they count cells.
 */
export function cellColumns(rows: readonly ExportRow[]): number[][] {
  const starts: number[][] = rows.map(() => [])
  for (const { row, col } of placements(rows).found) starts[row]?.push(col)
  return starts
}

/** The grid's width and height once the merges are resolved. */
export function tableSize(rows: readonly ExportRow[]): { width: number; height: number } {
  const { width, height } = placements(rows)
  return { width, height }
}

/** The grid as the page draws it: a merged cell's text stands in one slot and the rest are empty. */
export function tableGrid(rows: readonly ExportRow[]): string[][] {
  const { found, width, height } = placements(rows)

  const grid = Array.from({ length: height }, () => Array<string>(width).fill(''))
  for (const { row, col, cell } of found) {
    grid[row]![col] = cell.text
  }
  return grid
}

/**
 * The grid with every merged cell's text repeated into the slots it covers.
 *
 * This is the same table the page draws, and it is not the same file. A merge is a promise
 * the page can keep - "this label stands over these rows" - and a file has no merges to keep
 * it with: CSV and TSV carry one label in the first row of a group and nothing in
 * the rest, so sorting a column by price scatters the group's own name to the top of the
 * sheet while its numbers stay below. A file, therefore, repeats the label in every row the
 * merge covered (ADR-0105). Excel is the exception: it keeps the merge, because the format
 * has one.
 */
export function spreadGrid(rows: readonly ExportRow[]): string[][] {
  const { found, width, height } = placements(rows)

  const grid = Array.from({ length: height }, () => Array<string>(width).fill(''))
  for (const { row, col, cell } of found) {
    for (let dr = 0; dr < span(cell.rowspan); dr += 1) {
      for (let dc = 0; dc < span(cell.colspan); dc += 1) {
        const line = grid[row + dr]
        if (line && col + dc < width) line[col + dc] = cell.text
      }
    }
  }
  return grid
}

/** Excel in a Russian locale expects `;` and a BOM; anything else opens as one column. */
export function toCsv(rows: readonly ExportRow[]): string {
  const grid = spreadGrid(rows)
  if (grid.length === 0) return ''
  const lines = grid.map((row) => row.map((cell) => csvCell(plainCell(cell))).join(';'))
  return BOM + lines.join('\r\n')
}

/**
 * A cell as a spreadsheet reads it.
 *
 * OCR emits a non-breaking space inside "120 000" - it is one word to a line breaker and
 * one string to Excel, so the column of sums imports as text and sorts as text. The
 * characters are the same two words apart; only their kind changes.
 */
function plainCell(value: string): string {
  return value.replace(/[\u00a0\u202f]/gu, ' ')
}

function csvCell(value: string): string {
  return /[";\r\n]/.test(value) ? `"${value.replaceAll('"', '""')}"` : value
}
