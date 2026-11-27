import { useRef } from 'react'

import type { TableLayoutMeta, TableRow } from '@/lib/document'
import { plural } from '@/lib/format'
import { splitHeader } from '@/lib/page-table'
import { cellColumns, tableSize } from '@/lib/table'
import { useFitsAsGrid } from '@/hooks/useFitsAsGrid'
import { useScrollEdges } from '@/hooks/useScrollEdges'
import { columnAligns, previewColumns, previewPairs, previewTemplate } from '@/lib/table-fit'
import {
  captionOf,
  fragmentNote,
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
const PREVIEW_CELL_OPEN = 'py-1 pr-1.5'

/**
 * A table as a reader reads it in a small space: header and rows in a grid, no controls,
 * no cell selection, at most `max` body rows, the rest named by count. One component for
 * every surface that shows a table before the reader opens it (ADR-0112).
 *
 * `max` is five body rows, not the six of ADR-0112: at six the fragment stops being a
 * fragment, and five is the most the text version ever showed (ADR-0118).
 *
 * The grid is the answer to a measurement, not to a number of columns: four columns of
 * payments are 322 px, which fits a phone's 324 and not a citation panel's 304 (ADR-0118).
 * When the measured grid does not fit, the same rows are drawn as records — one card per row,
 * the heading as the name and the cell as the value. The mode is decided by `useOverflows`
 * after layout, so the first paint is the grid and a box too narrow for it corrects itself in
 * the same frame rather than guessing from a column count.
 *
 * The markup is `div` with table roles, not `<table>`: reading a table and writing one are
 * the same job here, and `WB03` keeps table markup on the server so the client cannot grow
 * a second opinion about what a table is (ADR-0106). The roles keep the accessibility tree
 * that a real table would have given for free.
 */
export function TablePreview({
  rows,
  meta,
  query = '',
  max = 5,
  index = 0,
  total,
  className,
}: {
  rows: readonly TableRow[]
  meta?: TableLayoutMeta | undefined
  query?: string
  max?: number
  /** The number of the window's first row in the table: 0 starts at the beginning. */
  index?: number
  /** How many rows the whole table has, when the server knows. */
  total?: number
  className?: string
}) {
  const { header, body } = splitHeader(rows, meta?.hasHeader)
  // Hooks come before the early return: a table that arrives empty must not skip them, or the
  // next render that has rows calls a different number of hooks than the one before it.
  const box = useRef<HTMLDivElement>(null)

  const shown = body.slice(0, max)
  const hidden = Math.max(0, body.length - max)
  // The grid is measured once, on every row the table has rather than on the rows the cut
  // shows: a column is as wide as its widest value, and that value may be on row nine.
  const columns = cellColumns(rows)
  const size = tableSize(rows)
  const layout = previewColumns(
    rows,
    columns,
    size.width,
    meta?.columnKinds && meta.columnKinds.length === size.width ? meta.columnKinds : undefined,
    meta?.slackColumn,
  )
  const aligns =
    meta?.columnAligns && meta.columnAligns.length === size.width
      ? meta.columnAligns
      : columnAligns(rows, columns, size.width)
  const totalRowSet = meta?.totalRows ? new Set(meta.totalRows) : null
  /** The grid column a cell of a row starts in: a span makes the two numbers differ. */
  const columnAt = (row: number, cell: number) => columns[row]?.[cell] ?? cell
  const hug = (column: number) => layout[column]?.kind === 'hug'

  // The measurement decides the mode. `key` is the content: a different window of rows is a
  // different table, and the width the last one needed says nothing about this one.
  const grid = useFitsAsGrid(box, `${rows.length}:${size.width}`)
  const edges = useScrollEdges(box, `${rows.length}:${size.width}:${grid}`, grid)
  // The cut applies to records exactly as it applies to the grid: a preview that showed six
  // rows as records and five as a grid would make `max` depend on the width of the box.
  const shownRows = header ? [header, ...shown] : shown
  const pairs = grid ? null : previewPairs(shownRows, header ? 0 : -1, columns, size.width)
  // The note says the reader is looking at a fragment, not at the table: where it starts and
  // whether it has a heading. An empty string means there is nothing to say.
  const note = fragmentNote({ index, total, headed: Boolean(header) })

  if (rows.length === 0) return null

  return (
    <div className={className}>
      <div
        ref={box}
        // A table that does not fit its box does not scroll here: it becomes records. So the
        // shade `.scroll-x` paints is not a promise this box makes — what it makes is the
        // mode, and `data-mode` is that promise written down. The box keeps its scroll and
        // its `tabIndex` for the grid that only just fits, where a fractional pixel really can
        // hide the last column (ADR-0118).
        role="region"
        aria-label="Таблица"
        tabIndex={0}
        data-mode={grid ? 'grid' : 'pairs'}
        data-scroll-left={grid && edges.left ? 'true' : undefined}
        data-scroll-right={grid && edges.right ? 'true' : undefined}
        className={`${grid ? 'scroll-x overflow-x-auto ' : ''}max-w-full outline-offset-2`}
      >
        {pairs ? (
          // Records, not cells: one card is one row of the table, its heading as the name.
          // `<dl>` and not a `div` with table roles — this is no longer a table on screen,
          // and announcing "таблица" over a list of name-value pairs would be a second,
          // wrong description of the same thing.
          <dl className="grid gap-0" aria-label={captionOf(header, body)}>
            {pairs.map((record, index) => (
              <div key={index} className="border-b border-rule/70 py-1 last:border-b-0">
                {record.map((pair, at) => (
                  <div key={at} className="flex items-baseline gap-3 py-0.5">
                    <dt className="w-2/5 shrink-0 font-mono text-caption text-ink-faint">
                      <Text value={pair.name} query={query} />
                    </dt>
                    <dd
                      className={`m-0 min-w-0 flex-1 text-small text-ink ${
                        pair.numeric ? 'text-right tabular-nums' : 'break-words'
                      }`}
                    >
                      <Text value={pair.value} query={query} />
                    </dd>
                  </div>
                ))}
              </div>
            ))}
          </dl>
        ) : (
          <div
            data-grid=""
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
            style={{
              gridTemplateColumns:
                layout.length === 1 ? 'minmax(min-content, 1fr)' : previewTemplate(layout),
            }}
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
              const gridLine = (header ? 1 : 0) + rowIndex
              const total = totalRowSet ? totalRowSet.has(gridLine) : isTotalRow(row.cells)
              const nextIsTotal =
                rowIndex + 1 < shown.length &&
                (totalRowSet
                  ? totalRowSet.has(gridLine + 1)
                  : isTotalRow(shown[rowIndex + 1]!.cells))
              const base =
                rowIndex === shown.length - 1 || nextIsTotal ? PREVIEW_CELL_OPEN : PREVIEW_CELL
              const draw = total ? totalClass : numericClass
              return (
                <div key={rowIndex} role="row" className="contents">
                  {row.cells.map((cell, cellIndex) => {
                    const column = columnAt(gridLine, cellIndex)
                    return (
                      <div
                        key={cellIndex}
                        role="cell"
                        className={`${draw(base, cell.text, cell.numeric)} align-top`}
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
        )}
      </div>
      {note ? (
        // The same shape as the "ещё N строк" line below: two notes under one preview must
        // not look like two different things. `note` is already phrased, so no `plural`.
        <p className="mt-1 text-center font-mono text-caption text-ink-faint">{note}</p>
      ) : null}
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
