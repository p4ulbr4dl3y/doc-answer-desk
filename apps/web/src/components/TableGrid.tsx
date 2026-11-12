import type { TableRow } from '@/lib/document'
import {
  captionOf,
  cellText,
  headerClass,
  isTotalLabel,
  isTotalRow,
  needsLabelColumn,
  numericClass,
  totalClass,
  totalLabel,
} from '@/lib/table-cell'
import { columnAligns, columnWidths } from '@/lib/table-fit'
import { tableSize } from '@/lib/table'

import type { RefObject } from 'react'

import { Text } from './Marker'

/**
 * The grid itself: headings, rows, the columns' widths and the total.
 *
 * It is drawn apart from the table's behaviour - the menu, the cut, the picked cell - because
 * what a table *looks* like and what it *does* are two reasons to change a file, and this
 * one is the first (ADR-0103).
 */
export function TableGrid({
  header,
  body,
  columns,
  expanded,
  cut,
  query,
  anchor,
  aim,
  pickable,
  onPick,
  bodyRef,
}: {
  header: TableRow | undefined
  body: TableRow[]
  columns: number[][]
  expanded: boolean
  /** Rows of the table are not on the screen: the caption has to say so. */
  cut: boolean
  query: string
  anchor: string | undefined
  aim: { row: number; cell: number } | null
  pickable: boolean
  onPick: (row: number, cell: number) => void
  bodyRef: RefObject<HTMLTableSectionElement | null>
}) {
  const rows = [...(header ? [header] : []), ...body]
  const size = tableSize(rows)
  const widths = columnWidths(rows, columns, size.width)
  const aligns = columnAligns(rows, columns, size.width)
  const label = needsLabelColumn(body)
  const top = columns[0] ?? []

  return (
    /* boundary-allow: WB03 ADR-0067 */ <table
      className="numeric w-full table-fixed border-collapse text-left text-body"
      data-expanded={expanded ? 'true' : undefined}
    >
      {/* `table-fixed` is the point: with the browser's own layout a `width: 100%` table
          honours the widths it is given only as a hint, and a long word steals room from a
          column of numbers. The widths come from `columnWidths`, which is content. */}
      {/* boundary-allow: WB03 ADR-0067 */}
      <colgroup>
        {/* The extra column of a total: the label stands where every other row's label
            stands, not in whichever cell the document left free. */}
        {/* boundary-allow: WB03 ADR-0067 */}
        {label ? <col className="col-hug whitespace-nowrap" /> : null}
        {widths.map((kind, index) => (
          // `auto` hugs its content and `min` takes the rest: in a fixed layout a column is
          // exactly as wide as it is told to be, so the ones that should shrink are told to.
          // boundary-allow: WB03 ADR-0067
          <col key={index} className={kind === 'auto' ? 'col-hug whitespace-nowrap' : ''} />
        ))}
      </colgroup>
      {/* A table is announced with its name: "таблица" alone is a shape, not a place in
          the document. The columns come from the header row the reader can see. */}
      {/* boundary-allow: WB03 ADR-0067 */}
      <caption className="sr-only">
        {`Таблица: ${captionOf(header, body)}${cut ? ', показаны не все строки' : ''}`}
      </caption>
      {header ? (
        /* boundary-allow: WB03 ADR-0067 */ <thead className="sticky top-0 z-10 bg-sheet">
          {/* boundary-allow: WB03 ADR-0067 */}
          <tr>
            {header.cells.map((cell, index) => (
              // boundary-allow: WB03 ADR-0067
              <th
                key={index}
                scope="col"
                colSpan={cell.colspan}
                rowSpan={cell.rowspan}
                className={headerClass(aligns[top[index] ?? index] === 'right')}
              >
                <span className={cellText(cell.text)}>
                  <Text value={cell.text} query={query} />
                </span>
              </th>
            ))}
            {/* The gutter above the totals' labels stays empty: a word in it would be
                read as a heading of a column of something. It is drawn, not written in. */}
            {label ? <th scope="col" className="border-b border-rule" /> : null}
            {/* boundary-allow: WB03 ADR-0067 */}
          </tr>
        </thead>
      ) : null}
      {/* boundary-allow: WB03 ADR-0067 */}
      <tbody ref={bodyRef} className="divide-y divide-rule/70">
        {body.map((row, rowIndex) => (
          /* boundary-allow: WB03 ADR-0067 */ <tr
            key={rowIndex}
            data-row={anchor ? rowIndex : undefined}
            // `.row-track` is the row under the pointer, named in `styles.css`: five columns
            // of numbers under one hairline are read as five lanes (ADR-0103).
            className={`row-track align-top transition-colors ${
              aim?.row === rowIndex ? 'bg-marker-soft/40' : ''
            }`}
          >
            {label ? (
              isTotalRow(row.cells) ? (
                // boundary-allow: WB03 ADR-0067
                <th
                  scope="row"
                  className="border-t-2 border-rule px-3 py-2 text-left align-top font-medium"
                >
                  {totalLabel(row.cells)}
                </th>
              ) : (
                /* boundary-allow: WB03 ADR-0067 */ <td className="px-3 py-2" />
              )
            ) : null}
            {row.cells.map((cell, cellIndex) => {
              // The label moved to the head of the row: drawing it twice would print
              // "Итого:" over the column of numbers it adds up.
              if (label && isTotalLabel(cell.text)) return null
              const tagged = aim?.row === rowIndex && aim.cell === cellIndex
              return (
                /* boundary-allow: WB03 ADR-0067 */ <td
                  key={cellIndex}
                  colSpan={cell.colspan}
                  rowSpan={cell.rowspan}
                  data-cell={`${rowIndex}-${cellIndex}`}
                  id={`cell-${rowIndex}-${cellIndex}`}
                  // A tap picks a cell too: on a phone the finger is the cursor, and a mode
                  // that only the keyboard could walk would answer the tap with nothing.
                  onClick={pickable ? () => onPick(rowIndex, cellIndex) : undefined}
                  className={`${
                    isTotalRow(row.cells)
                      ? totalClass('px-3 py-2', cell.text)
                      : numericClass('px-3 py-2', cell.text)
                  } ${pickable ? 'cursor-pointer' : ''} ${
                    tagged ? 'outline outline-2 -outline-offset-2 outline-marker' : ''
                  }`}
                >
                  <span className={cellText(cell.text)}>
                    <Text value={cell.text} query={query} />
                  </span>
                  {/* boundary-allow: WB03 ADR-0067 */}
                </td>
              )
            })}
            {/* boundary-allow: WB03 ADR-0067 */}
          </tr>
        ))}
      </tbody>
      {/* boundary-allow: WB03 ADR-0067 */}
    </table>
  )
}
