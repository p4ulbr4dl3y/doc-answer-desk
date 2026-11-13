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
      <table className="w-full border-collapse text-left text-small">
        <caption className="sr-only">{captionOf(header, body)}</caption>
        {header ? (
          <thead>
            <tr>
              {header.cells.map((cell, index) => (
                <th
                  key={index}
                  scope="col"
                  colSpan={cell.colspan}
                  rowSpan={cell.rowspan}
                  className={headerClass()}
                >
                  <span className={cellText(cell.text, true)}>
                    <Text value={cell.text} query={query} />
                  </span>
                </th>
              ))}
            </tr>
          </thead>
        ) : null}
        <tbody className="divide-y divide-rule/70">
          {shown.map((row, rowIndex) => {
            const total = isTotalRow(row.cells)
            return (
              <tr key={rowIndex} className="align-top">
                {row.cells.map((cell, cellIndex) => {
                  const draw = total ? totalClass : numericClass
                  return (
                    <td
                      key={cellIndex}
                      colSpan={cell.colspan}
                      rowSpan={cell.rowspan}
                      className={draw('px-2 py-1', cell.text)}
                    >
                      <span className={cellText(cell.text, true)}>
                        <Text value={cell.text} query={query} />
                      </span>
                    </td>
                  )
                })}
              </tr>
            )
          })}
        </tbody>
      </table>
      {hidden > 0 ? (
        <p className="mt-1 text-center font-mono text-caption text-ink-faint">
          ещё {hidden} {plural(hidden, 'строка', 'строки', 'строк')}
        </p>
      ) : null}
    </div>
  )
}

export default TablePreview
