import type { TableRow } from '@/lib/document'
import { plural } from '@/lib/format'
import { splitHeader } from '@/lib/page-table'
import { cellColumns, tableSize } from '@/lib/table'
import { columnAligns, previewColumns, previewTemplate } from '@/lib/table-fit'
import {
  captionOf,
  cellText,
  headerClass,
  isTotalRow,
  numericClass,
  totalClass,
} from '@/lib/table-cell'

import { Text } from './Marker'

/**
 * The padding of a preview cell: 6 px on the right, none on the left.
 *
 * The step between two columns of a fragment is 6 px, not the 16 a page uses, and it is
 * taken on one side so that the first column starts where the text starts. Measured: eight
 * columns of a смета with `px-2` spend 128 px on padding alone and measure 719 px, which
 * does not fit the 574 px of a search row; at 6 px on the right they measure 529 and fit
 * (ADR-0118, the prototype's `table.t th, table.t td { padding: 6px 6px 6px 0 }`).
 */
const PREVIEW_CELL = 'border-b border-rule/70 py-1 pr-1.5'

/**
 * A table as a reader reads it in a small space: header and rows in a grid, no controls,
 * no cell selection, at most `max` body rows, the rest named by count. One component for
 * every surface that shows a table before the reader opens it (ADR-0112).
 *
 * `max` is five body rows, not the six of ADR-0112: at six the fragment stops being a
 * fragment, and five is the most the text version ever showed (ADR-0118).
 *
 * The markup is `div` with table roles, not `<table>`: reading a table and writing one are
 * the same job here, and `WB03` keeps table markup on the server so the client cannot grow
 * a second opinion about what a table is (ADR-0106). The roles keep the accessibility tree
 * that a real table would have given for free.
 */
export function TablePreview({
  rows,
  query = '',
  max = 5,
  className,
}: {
  rows: readonly TableRow[]
  query?: string
  max?: number
  className?: string
}) {
  const { header, body } = splitHeader(rows)
  if (rows.length === 0) return null

  const shown = body.slice(0, max)
  const hidden = Math.max(0, body.length - max)
  // The grid is measured once, on every row the table has rather than on the rows the cut
  // shows: a column is as wide as its widest value, and that value may be on row nine.
  const columns = cellColumns(rows)
  const size = tableSize(rows)
  const layout = previewColumns(rows, columns, size.width)
  const aligns = columnAligns(rows, columns, size.width)
  /** The grid column a cell of a row starts in: a span makes the two numbers differ. */
  const columnAt = (row: number, cell: number) => columns[row]?.[cell] ?? cell
  const hug = (column: number) => layout[column]?.kind === 'hug'

  return (
    // A table wider than the box scrolls sideways, and `scroll-x` shades the edge it
    // continues past: a silent `overflow` cut reads as the end of the table (ADR-0118).
    <div className={className}>
      <div
        role="region"
        aria-label="Таблица"
        tabIndex={0}
        className="scroll-x max-w-full overflow-x-auto outline-offset-2"
      >
        <div
          role="table"
          aria-label={captionOf(header, body)}
          className="numeric grid min-w-full items-start text-left text-small"
          // Measured columns, not `repeat(N, 1fr)`: eight columns divided evenly drew every
          // cell 69 px wide over a 130 px text (D8 of the audit). A column of numbers takes
          // its own width; the column of words takes the room the box has left. There is no
          // `w-max` here on purpose: it pins the grid to max-content, where `1fr` resolves to
          // the words' full width and the whole table is 587 px inside a 554 px box that had
          // 443 px of room for that column (measured). `min-w-full` lets the grid take the
          // box and grow past it only when the numbers alone do not fit.
          style={{ gridTemplateColumns: previewTemplate(layout) }}
        >
          {header ? (
            <div role="row" className="contents">
              {header.cells.map((cell, index) => {
                const column = columnAt(0, index)
                return (
                  <div
                    key={index}
                    role="columnheader"
                    className={headerClass(aligns[column] === 'right', true)}
                    style={span(cell.colspan, cell.rowspan)}
                  >
                    <span className={cellText(cell.text, hug(column))}>
                      <Text value={cell.text} query={query} />
                    </span>
                  </div>
                )
              })}
            </div>
          ) : null}
          {shown.map((row, rowIndex) => {
            const total = isTotalRow(row.cells)
            const draw = total ? totalClass : numericClass
            return (
              <div key={rowIndex} role="row" className="contents">
                {row.cells.map((cell, cellIndex) => {
                  const column = columnAt((header ? 1 : 0) + rowIndex, cellIndex)
                  return (
                    <div
                      key={cellIndex}
                      role="cell"
                      className={`${draw(PREVIEW_CELL, cell.text)} align-top`}
                      style={span(cell.colspan, cell.rowspan)}
                    >
                      <span className={cellText(cell.text, hug(column))}>
                        <Text value={cell.text} query={query} />
                      </span>
                    </div>
                  )
                })}
              </div>
            )
          })}
        </div>
      </div>
      {hidden > 0 ? (
        <p className="mt-1 text-center font-mono text-caption text-ink-faint">
          ещё {hidden} {plural(hidden, 'строка', 'строки', 'строк')}
        </p>
      ) : null}
    </div>
  )
}

/** Colspan and rowspan are grid spans: a cell covers exactly the tracks it claimed. */
function span(colspan: number, rowspan: number) {
  return {
    gridColumn: colspan > 1 ? `span ${colspan}` : undefined,
    gridRow: rowspan > 1 ? `span ${rowspan}` : undefined,
  }
}

export default TablePreview
