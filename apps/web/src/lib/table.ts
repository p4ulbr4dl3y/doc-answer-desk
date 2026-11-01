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
export function tableGrid(rows: readonly ExportRow[]): string[][] {
  type Placement = { row: number; col: number; cell: ExportCell }
  const placements: Placement[] = []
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
      placements.push({ row: rowIndex, col, cell })
      width = Math.max(width, col + colspan)
      height = Math.max(height, rowIndex + rowspan)
      col += colspan
    }
  }

  const grid = Array.from({ length: height }, () => Array<string>(width).fill(''))
  for (const { row, col, cell } of placements) {
    grid[row]![col] = cell.text
  }
  return grid
}

/** Excel in a Russian locale expects `;` and a BOM; anything else opens as one column. */
export function toCsv(rows: readonly ExportRow[]): string {
  const grid = tableGrid(rows)
  if (grid.length === 0) return ''
  const lines = grid.map((row) => row.map(csvCell).join(';'))
  return BOM + lines.join('\r\n')
}

function csvCell(value: string): string {
  return /[";\r\n]/.test(value) ? `"${value.replaceAll('"', '""')}"` : value
}

/**
 * TSV for the clipboard. A tab or a line break cannot travel unquoted without splitting
 * the cell in two, so such a field is quoted the same way a CSV field is.
 */
export function toTsv(rows: readonly ExportRow[]): string {
  const grid = tableGrid(rows)
  return grid.map((row) => row.map(tsvCell).join('\t')).join('\n')
}

function tsvCell(value: string): string {
  return /["\t\r\n]/.test(value) ? `"${value.replaceAll('"', '""')}"` : value
}

/**
 * A Markdown table. The first row becomes the header because Markdown has no table
 * without one; a pipe inside a cell is escaped and a line break becomes `<br>` so one
 * record cannot split into two.
 */
export function toMarkdown(rows: readonly ExportRow[]): string {
  const grid = tableGrid(rows)
  const first = grid[0]
  if (!first) return ''
  const columns = first.length
  if (columns === 0) return ''

  const line = (cells: readonly string[]) =>
    `| ${Array.from({ length: columns }, (_, index) => markdownCell(cells[index] ?? '')).join(' | ')} |`

  const separator = `| ${Array.from({ length: columns }, () => '---').join(' | ')} |`
  return [line(first), separator, ...grid.slice(1).map(line)].join('\n')
}

function markdownCell(value: string): string {
  return value.replaceAll('\\', '\\\\').replaceAll('|', '\\|').replace(/\r?\n/g, '<br>')
}
