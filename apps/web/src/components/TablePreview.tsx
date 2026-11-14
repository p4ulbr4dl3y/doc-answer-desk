import type { TableRow } from '@/lib/document'
import { plural } from '@/lib/format'
import { splitHeader } from '@/lib/page-table'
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
 * A table as a reader reads it in a small space: header and rows in a grid, no controls,
 * no cell selection, at most `max` body rows, the rest named by count. One component for
 * every surface that shows a table before the reader opens it (ADR-0112).
 *
 * The markup is `div` with table roles, not `<table>`: reading a table and writing one are
 * the same job here, and `WB03` keeps table markup on the server so the client cannot grow
 * a second opinion about what a table is (ADR-0106). The roles keep the accessibility tree
 * that a real table would have given for free.
 */
export function TablePreview({
  rows,
  query = '',
  max = 6,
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

  return (
    <div className={className}>
      <div
        role="table"
        aria-label={captionOf(header, body)}
        className="grid w-full items-start text-left text-small"
        style={{ gridTemplateColumns: `repeat(${width(header, shown)}, minmax(0, 1fr))` }}
      >
        {header ? (
          <div role="row" className="contents">
            {header.cells.map((cell, index) => (
              <div
                key={index}
                role="columnheader"
                className={headerClass()}
                style={span(cell.colspan, cell.rowspan)}
              >
                <span className={cellText(cell.text, true)}>
                  <Text value={cell.text} query={query} />
                </span>
              </div>
            ))}
          </div>
        ) : null}
        {shown.map((row, rowIndex) => {
          const total = isTotalRow(row.cells)
          const draw = total ? totalClass : numericClass
          return (
            <div key={rowIndex} role="row" className="contents">
              {row.cells.map((cell, cellIndex) => (
                <div
                  key={cellIndex}
                  role="cell"
                  className={`${draw('border-b border-rule/70 px-2 py-1', cell.text)} align-top`}
                  style={span(cell.colspan, cell.rowspan)}
                >
                  <span className={cellText(cell.text, true)}>
                    <Text value={cell.text} query={query} />
                  </span>
                </div>
              ))}
            </div>
          )
        })}
      </div>
      {hidden > 0 ? (
        <p className="mt-1 text-center font-mono text-caption text-ink-faint">
          ещё {hidden} {plural(hidden, 'строка', 'строки', 'строк')}
        </p>
      ) : null}
    </div>
  )
}

/** Columns to lay the grid out in: the widest row wins, spans included. */
function width(header: TableRow | undefined, rows: readonly TableRow[]): number {
  const counts = [...(header ? [header] : []), ...rows].map((row) =>
    row.cells.reduce((sum, cell) => sum + Math.max(1, cell.colspan), 0),
  )
  return Math.max(1, ...counts)
}

/** Colspan and rowspan are grid spans: a cell covers exactly the tracks it claimed. */
function span(colspan: number, rowspan: number) {
  return {
    gridColumn: colspan > 1 ? `span ${colspan}` : undefined,
    gridRow: rowspan > 1 ? `span ${rowspan}` : undefined,
  }
}

export default TablePreview
