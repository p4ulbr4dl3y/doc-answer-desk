import { useEffect, useRef, useState } from 'react'

import { useCopy } from '@/hooks/useCopy'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import { useRowClip } from '@/hooks/useRowClip'
import type { TableRow } from '@/lib/document'
import { plural } from '@/lib/format'
import { saveAs } from '@/lib/download'
import { firstHitRow } from '@/lib/find'
import { scopeOf, splitHeader } from '@/lib/page-table'
import { cellColumns, spreadGrid, tableSize, toCsv, toMarkdown, toTsv } from '@/lib/table'
import {
  captionOf,
  cellText,
  headerClass,
  isTotalRow,
  numericClass,
  totalClass,
} from '@/lib/table-cell'
import { columnAligns, columnKinds } from '@/lib/table-fit'
import { groupItems } from '@/lib/table-menu'
import { aimName, moveAim, type Aim, type Direction } from '@/lib/table-pick'
import { columnSlice, rowSlice } from '@/lib/table-slice'
import { sheetName, xlsxBlob } from '@/lib/xlsx'

import { ActionsMenu } from './ActionsMenu'
import { CellPick } from './CellPick'
import { Button } from './ui'
import { Text } from './Marker'

/**
 * How tall a cut table stands before it is cut.
 *
 * In rows, not pixels: the box is sized so a whole number of rows fits, and a clip that
 * cuts a row through the middle reads as a rendering bug. The height is the maximum; a
 * table with four rows is four rows tall.
 */
const CUT_ROWS = 6

export function DocumentTable({
  rows,
  query,
  anchor,
}: {
  rows: TableRow[]
  query: string
  /** The table's address on the page (`block-<id>`), so a search can scroll to it. */
  anchor?: string | undefined
}) {
  const [expanded, setExpanded] = useState(false)
  // The picked cell is the whole mode: `null` means the reader is reading. While it is set,
  // the table answers the arrow keys and says which cell is picked - a mode the reader can
  // see, move in and leave.
  const [aim, setAim] = useState<Aim | null>(null)
  const show = aim !== null
  // The query the reader said "collapse" about. A search opens a table; the same search must
  // not reopen it the moment the reader closes it, and a new query is a new question.
  const [dismissed, setDismissed] = useState('')
  const scrollerRef = useRef<HTMLDivElement>(null)
  // The table's own root: a query on `document` would open the row of the first table on the
  // page that happened to match, which on a document of ninety tables is the wrong one.
  const root = useRef<HTMLDivElement>(null)
  const bodyRef = useRef<HTMLTableSectionElement>(null)
  const { state, copy } = useCopy()
  // The table speaks about itself in the same words an answer does: one act, one feedback.
  const notice =
    state === 'failed' ? 'Не удалось скопировать' : state === 'copied' ? 'Скопировано' : ''

  // Entering the mode moves the focus to the table: the menu hands it back to its own
  // trigger button, and a mode whose keys only work after the reader guesses they must Tab
  // into the box first is not a keyboard mode.
  useEffect(() => {
    if (show) scrollerRef.current?.focus()
  }, [show])

  const { header, body } = splitHeader(rows)
  const columns = cellColumns(rows)
  // The grid's own shape, measured once: a span makes a cell's position in `row.cells` and
  // its column two different numbers, and both the widths and the headings' edges are read
  // by column (ADR-0104).
  const size = tableSize(rows)
  const kinds = columnKinds(rows, columns, size.width)
  const aligns = columnAligns(rows, columns, size.width)
  /** The grid column a cell of a row starts in. */
  const columnAt = (row: number, cell: number) => columns[row]?.[cell] ?? cell
  // A hit inside a cut table is a hit the reader cannot see: the find bar counts it, marks
  // it, and the table still shows six rows. The table opens itself instead. The decision is a
  // function of the query and of what the reader dismissed, so it is made in render:
  // `cut` below already knows about it, and there is no frame that draws the wrong table.
  const hitRow = query.trim().length >= 2 ? firstHitRow(body, query) : null
  const findKey = `${anchor ?? ''}:${query}`
  const opens = hitRow !== null && !expanded && dismissed !== findKey
  const found = hitRow !== null && dismissed !== findKey
  // `body` is the table minus its header row: eight body rows is the most a cut table
  // shows, and a ninth is what the button is for.
  const tall = body.length > CUT_ROWS
  const cut = tall && !expanded && !opens
  /** The clip ends on a row boundary; `null` means the table stands whole. */
  const clip = useRowClip(bodyRef, `${rows.length}:${expanded}`, CUT_ROWS)
  /** A cut table says so: the last row is not the end of the table. */
  const more = useMoreBelow(scrollerRef, `${rows.length}:${expanded}:${clip}`)
  // The rows past the cut are the rows the reader cannot see: counted from the data, not
  // guessed from the box, so the button and the table cannot disagree.
  const hidden = cut ? Math.max(0, body.length - CUT_ROWS) : 0

  // The row is revealed by the decision above; the scroll waits for that commit. It runs
  // before the early return, like every other hook, so an empty table and a full one call
  // the same hooks in the same order.
  useEffect(() => {
    if (!opens || hitRow === null) return
    const frame = requestAnimationFrame(() => {
      const row = root.current?.querySelector<HTMLElement>(`[data-row="${hitRow}"]`)
      row?.scrollIntoView?.({ block: 'center', inline: 'nearest' })
    })
    return () => cancelAnimationFrame(frame)
    // `findKey` and `hitRow` are the whole answer; a frame on every render would scroll the
    // page under a reader who is reading it.
  }, [findKey, opens, hitRow])

  if (rows.length === 0) return null

  // A mode needs a subject for the keyboard: the arrows walk the cells while one is picked,
  // Escape leaves, and the status line names the cell by its column heading rather than by
  // "ячейка 1·1" - a coordinate the reader has to count to.
  const aimText = aim ? (body[aim.row]?.cells[aim.cell]?.text ?? '') : ''
  // The picked cell in the grid's own coordinates: `aim` counts the rows of the body, and
  // the grid counts the heading row too (ADR-0105).
  const gridRow = aim === null ? 0 : aim.row + (header ? 1 : 0)
  const aimColumn = aim === null ? 0 : columnAt(gridRow, aim.cell)
  const pickable = show
  const aimWhere = aim === null ? '' : aimName(rows, columns, aim, header ? 1 : 0)

  function aimAt(direction: Direction) {
    if (aim === null) return
    const next = moveAim(body, columns.slice(header ? 1 : 0), aim, direction)
    setAim(next)
    // A cell past the edge of the box is picked and invisible: the box has to follow the
    // pick, or the reader moves a selection they cannot see.
    const cell = document.querySelector(`[data-cell="${next.row}-${next.cell}"]`)
    cell?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }

  function downloadCsv() {
    saveAs(new Blob([toCsv(rows)], { type: 'text/csv;charset=utf-8' }), 'таблица.csv')
  }

  // Excel is the format a table is asked for in: it is where the column is summed, sorted
  // and pasted into a slide. CSV is still offered - it is the raw export a script reads, and
  // nothing should take it away - but it is no longer the only file a reader can download.
  // The writer agrees with the page because both read the cell through `readNumber`.
  function downloadXlsx() {
    saveAs(
      xlsxBlob(rows, { header: header !== undefined }),
      `${sheetName(captionOf(header, body))}.xlsx`,
    )
  }

  return (
    // One control per table instead of a row of them: a document with ninety-nine tables
    // used to put three buttons above each, inside the text the reader came for. The menu
    // keeps the same actions one click away and out of the reading flow.
    <div
      ref={root}
      className="my-3 min-w-0"
      data-table="true"
      id={anchor ? `table-${anchor}` : undefined}
      // The mode owns the keys wherever the focus is inside the table: the bar's buttons, the
      // cell the reader just copied, the box itself. Escape is the way out, and it must not
      // travel further up the page and close the surface the table lives in.
      onKeyDown={
        pickable
          ? (event) => {
              const step: Record<string, Direction | undefined> = {
                ArrowUp: 'up',
                ArrowDown: 'down',
                ArrowLeft: 'left',
                ArrowRight: 'right',
              }
              const direction = step[event.key]
              if (direction) {
                event.preventDefault()
                aimAt(direction)
                return
              }
              if (event.key === 'Escape') {
                event.stopPropagation()
                setAim(null)
              }
            }
          : undefined
      }
    >
      <div className="mb-1 flex items-center justify-end gap-2">
        {notice ? (
          <span role="status" className="mr-auto pl-1 font-mono text-caption text-ink-faint">
            {notice}
          </span>
        ) : null}
        <ActionsMenu
          label="Действия с таблицей"
          items={groupItems([
            // Copy: the table as text. TSV keeps the columns in a spreadsheet and in a chat,
            // Markdown is what a note or a ticket keeps.
            {
              group: 'copy',
              groupLabel: 'Скопировать',
              label: 'Как текст',
              onSelect: () => void copy(toTsv(rows)),
            },
            {
              group: 'copy',
              label: 'Markdown',
              onSelect: () => void copy(toMarkdown(rows)),
            },
            // Download: two files, two readers. CSV is the raw export a script reads; Excel
            // is the one a person sums a column in, and it is a real workbook, not a rename.
            {
              group: 'download',
              groupLabel: 'Скачать',
              label: 'CSV',
              onSelect: downloadCsv,
            },
            { group: 'download', label: 'Excel', onSelect: downloadXlsx },
            // Read: the modes that change how the table reads, not what leaves it.
            {
              group: 'read',
              groupLabel: 'Таблица',
              label: 'Выбрать ячейку',
              onSelect: () => setAim({ row: 0, cell: 0 }),
            },
            ...(tall
              ? [
                  {
                    group: 'read' as const,
                    label: expanded ? 'Свернуть' : 'Показать все строки',
                    onSelect: () => {
                      // Collapsing a table a search opened says "I have seen it": the query
                      // that opened it must not open it again on the next render.
                      if (expanded && opens) setDismissed(findKey)
                      setExpanded((value) => !value)
                    },
                  },
                ]
              : []),
          ])}
        />
      </div>
      {/* A table wider than the column is a place of its own: its box scrolls sideways, and
          on a screen with room it may use the width the sheet has, which is wider than the
          measure a paragraph is read at. */}
      <div
        ref={scrollerRef}
        role="region"
        aria-label="Таблица"
        // A box that scrolls and cannot be reached by Tab is a box a keyboard reader cannot
        // read: the columns past the edge are there and unreachable. `tabIndex` is what
        // makes the arrow keys move this box instead of the page (aria-label names it).
        tabIndex={0}
        className={`scroll-x max-w-full overflow-x-auto border border-rule bg-sheet outline-offset-2 md:-mx-6 md:w-[calc(100%+3rem)] md:max-w-[calc(var(--container-sheet)-2*var(--pad-sheet)+3rem)] ${
          cut ? 'overflow-y-auto' : ''
        } ${cut && more ? 'scroll-shade' : ''} ${
          // A table a search sent the reader to is read in the page, not in a box: the found
          // row must not sit inside a vertical scroll area inside a page that also scrolls.
          found ? 'md:max-h-none max-h-none overflow-y-visible' : ''
        }`}
        // A clip that ends between two rows, not inside one.
        style={cut && clip ? { maxHeight: `${clip}px` } : undefined}
        // A table the reader found by searching is read in the flow of the page: a box that
        // scrolls sideways and stands 600px tall turns the document's own find into a
        // scrollbar hunt, and the found row is somewhere inside a scroll area inside a page.
        data-found={found ? 'true' : undefined}
      >
        {/* boundary-allow: WB03 ADR-0067 */}
        <table
          className="numeric w-full border-collapse text-left text-body"
          data-expanded={expanded ? 'true' : undefined}
        >
          {/* A table is announced with its name: "таблица" alone is a shape, not a place in
              the document. The columns come from the header row the reader can see. */}
          <caption className="sr-only">
            {`Таблица: ${captionOf(header, body)}${tall ? ', показаны не все строки' : ''}`}
          </caption>
          {header ? (
            <thead className="sticky top-0 z-10 bg-paper">
              {/* boundary-allow: WB03 ADR-0067 */}
              <tr>
                {header.cells.map((cell, index) => {
                  const column = columnAt(0, index)
                  return (
                    <th
                      key={index}
                      scope={scopeOf(cell, 0, column) ?? 'col'}
                      colSpan={cell.colspan}
                      rowSpan={cell.rowspan}
                      className={headerClass(aligns[column] === 'right')}
                    >
                      <span className={cellText(cell.text, kinds[column] === 'hug')}>
                        <Text value={cell.text} query={query} />
                      </span>
                    </th>
                  )
                })}
                {/* boundary-allow: WB03 ADR-0067 */}
              </tr>
            </thead>
          ) : null}
          <tbody ref={bodyRef} className="divide-y divide-rule/70">
            {body.map((row, rowIndex) => (
              /* boundary-allow: WB03 ADR-0067 */ <tr
                key={rowIndex}
                data-row={anchor ? rowIndex : undefined}
                // `.row-track` is the row under the pointer, named in `styles.css`: five columns
                // of numbers under one hairline are read as five lanes, and the eye needs the
                // row, not the line (ADR-0104). A picked row keeps its own marker instead.
                className={`align-top ${aim?.row === rowIndex ? 'bg-marker-soft/40' : 'row-track'}`}
              >
                {row.cells.map((cell, cellIndex) => {
                  const column = columnAt((header ? 1 : 0) + rowIndex, cellIndex)
                  const address = `${rowIndex}-${cellIndex}`
                  const tagged = aim?.row === rowIndex && aim.cell === cellIndex
                  const scope = scopeOf(cell, rowIndex + (header ? 1 : 0), column)
                  const Tag = scope ? 'th' : 'td'
                  const draw = isTotalRow(row.cells) ? totalClass : numericClass
                  return (
                    /* boundary-allow: WB03 ADR-0067 */ <Tag
                      key={cellIndex}
                      scope={scope}
                      colSpan={cell.colspan}
                      rowSpan={cell.rowspan}
                      data-cell={address}
                      // The ring is the picked cell, and it is drawn on the cell itself: a
                      // button inside the first cell was the old "mode", and it looked like
                      // an invitation to copy that one cell rather than a place the reader
                      // could move.
                      id={`cell-${address}`}
                      // A tap picks a cell too: on a phone the finger is the cursor, and the
                      // mode that could only be walked with a keyboard would leave the
                      // reader tapping the one cell they wanted and getting nothing.
                      onClick={
                        pickable ? () => setAim({ row: rowIndex, cell: cellIndex }) : undefined
                      }
                      className={`${draw('px-3 py-2', cell.text)} ${
                        pickable ? 'cursor-pointer' : ''
                      } ${tagged ? 'outline outline-2 -outline-offset-2 outline-marker' : ''}`}
                    >
                      <span className={cellText(cell.text, kinds[column] === 'hug')}>
                        <Text value={cell.text} query={query} />
                      </span>
                    </Tag>
                  )
                })}
                {/* boundary-allow: WB03 ADR-0067 */}
              </tr>
            ))}
          </tbody>
          {/* boundary-allow: WB03 ADR-0067 */}
        </table>
      </div>
      {cut ? (
        <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
          <Button variant="ghost" size="sm" onClick={() => setExpanded(true)}>
            {/* The count the reader can see, not the number of rows in the data: the button
                used to promise "все 7 строк" about a table whose last three were already on
                the screen, and a promise a reader can check and find false costs the whole
                page its credibility. */}
            {hidden > 0
              ? `Показать ещё ${hidden} ${plural(hidden, 'строку', 'строки', 'строк')}`
              : 'Показать всю таблицу'}
          </Button>
        </div>
      ) : null}
      {tall ? (
        <p className="mt-1 text-center font-mono text-caption text-ink-faint">
          {/* Counted as the reader counts them: the header row is a row on the screen, and
              "6 из 8" about a table of nine drawn rows is a number that does not check out. */}
          {/* The count follows the table on screen: a table opened by a search shows all of
              it, and a caption that still says "показано 7 из 13" under thirteen rows is the
              kind of number a reader checks and stops trusting. */}
          {expanded || opens
            ? `Все ${rows.length} ${plural(rows.length, 'строка', 'строки', 'строк')} на экране`
            : `Показано ${Math.min(CUT_ROWS, body.length) + (header ? 1 : 0)} из ${rows.length}`}
        </p>
      ) : null}
      {/* The mode speaks: what is picked, how to move, and the three sizes of what can
          leave the table - the cell, the row it stands in, the column it belongs to. */}
      {aim ? (
        <CellPick
          where={aimWhere}
          text={aimText}
          onCopy={() => void copy(aimText)}
          onCopyRow={() => void copy(rowSlice(spreadGrid(rows), gridRow, header !== undefined))}
          onCopyColumn={() =>
            void copy(columnSlice(spreadGrid(rows), aimColumn, header !== undefined))
          }
          onClose={() => setAim(null)}
        />
      ) : null}
    </div>
  )
}
