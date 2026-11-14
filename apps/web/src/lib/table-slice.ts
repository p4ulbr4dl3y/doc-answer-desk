/**
 * A row and a column taken out of the table, as text.
 *
 * The table's own actions take the whole table or one cell, and what a reader most often
 * wants is in between: the one line their question is about, or the one column they are
 * comparing across. A cell copied out of a table is a number without a name - it lands in a
 * note as a bare "120 000", and a week later nobody knows what it measured.
 *
 * So a row and a column travel under their names, and the grid is tab-separated, which is
 * what a spreadsheet and a chat both paste as columns. The merge is already repeated by
 * `spreadGrid`, so a row keeps the name its group stands under even when the group's label
 * was printed once, over the top of it (ADR-0105).
 */

/** A name over the slice, or the slice alone when the table has no names to give it. */
function named(lines: readonly string[], name: string): string {
  return name === '' ? lines.join('\n') : [name, ...lines].join('\n')
}

/** The headings of a grid, or none when its first row is not a heading row. */
function headings(grid: readonly (readonly string[])[], header: boolean): string[] {
  return header ? [...(grid[0] ?? [])] : []
}

/** A row of a table: the names of its columns, then the row itself, one paste apart. */
export function rowSlice(
  grid: readonly (readonly string[])[],
  row: number,
  header: boolean,
): string {
  const names = headings(grid, header).join('\t')
  return named([(grid[row] ?? []).join('\t')], names)
}

/** A column of a table: its own heading, then its values one per line. */
export function columnSlice(
  grid: readonly (readonly string[])[],
  column: number,
  header: boolean,
): string {
  const name = headings(grid, header)[column] ?? ''
  return named(
    (header ? grid.slice(1) : grid).map((row) => row[column] ?? ''),
    name,
  )
}

/**
 * A fragment of a table as a paste into a spreadsheet: the headings, then the rows.
 *
 * A fragment is the same case `rowSlice` was built for, one row up: the reader takes the
 * window they were shown, and a window copied as `| Период · Сумма` lands in one column as
 * text. Tabs are what a spreadsheet reads as columns, so the headings travel too — data
 * without names is what ADR-0118 set out to stop (ADR-0105 for the page's own slices).
 *
 * `header` is the window's own heading row, empty when the table has none. ADR-0118 asks for
 * the column names from `table_head` in that case, and the wire has no `table_head`: the
 * window carries only the heading the table printed. So a window from the tail of a table
 * copies its rows without names, and that limit is recorded rather than papered over.
 *
 * An empty cell is an empty field between two tabs, never a missing one: dropping it would
 * move the next value under the wrong heading (И3 of the fragment audit). A row that says
 * nothing at all is dropped, since a blank line in a pasted column is not a record.
 */
export function windowSlice(window: {
  header: readonly string[]
  rows: readonly (readonly string[])[]
}): string {
  const body = window.rows
    .filter((row) => row.some((cell) => cell.trim() !== ''))
    .map((row) => row.join('\t'))
  const lines = window.header.length > 0 ? [window.header.join('\t'), ...body] : body
  return lines.join('\n')
}
