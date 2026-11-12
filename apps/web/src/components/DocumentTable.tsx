import { useRef, useState } from 'react'

import { useCopy } from '@/hooks/useCopy'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import { useRowClip } from '@/hooks/useRowClip'
import type { TableRow } from '@/lib/document'
import { plural } from '@/lib/format'
import { saveAs } from '@/lib/download'
import { isNumericCell, scopeOf, splitHeader } from '@/lib/page-table'
import { cellColumns, toCsv, toMarkdown, toTsv } from '@/lib/table'
import { sheetName, xlsxBlob } from '@/lib/xlsx'

import { ActionsMenu } from './ActionsMenu'
import { Button, CloseButton } from './ui'
import { Text } from './Marker'

/** A cell short enough to be a label or a number, and not prose. */
const SHORT_CELL = 24

/**
 * How tall a cut table stands before it is cut.
 *
 * In rows, not pixels: the box is sized so a whole number of rows fits, and a clip that
 * cuts a row through the middle reads as a rendering bug. The height is the maximum; a
 * table with four rows is four rows tall.
 */
const CUT_ROWS = 6

/**
 * A table on a phone has one honest choice: keep the columns whole and let the box scroll,
 * or squeeze them until words are cut in half. Six columns in 322px is never readable, so
 * short cells hold their line, the table takes the width it needs, and `.scroll-x` says
 * there is more. Long cells are prose and still wrap — hyphenated, not chopped.
 */
function cellText(text: string): string {
  const wraps = 'whitespace-pre-line break-words hyphens-auto'
  // Only a narrow screen needs the trade: a phone cannot fit six columns, and a label cut
  // in half reads worse than a scroll. On a sheet there is room, and wrapping is right.
  return text.trim().length <= SHORT_CELL ? `${wraps} max-md:whitespace-pre` : wraps
}

/**
 * A money value with a fixed number of decimals: the only cells that read as a column
 * without alignment, because their decimal separators line up by themselves.
 */
const FIXED_DECIMALS = /[.,]\d{2}(?:[^\d]|$)/

function numericClass(base: string, text: string): string {
  if (!isNumericCell(text)) return base
  return `${base} text-right tabular-nums${FIXED_DECIMALS.test(text.trim()) ? ' whitespace-nowrap' : ''}`
}

/** The table's own name: its columns, and which row they label. */
function caption(header: TableRow | undefined, body: TableRow[]): string {
  const labels = (header?.cells ?? body[0]?.cells ?? [])
    .map((cell) => cell.text.trim())
    .filter(Boolean)
  return labels.length > 0 ? labels.join(', ') : 'без заголовков'
}

export function DocumentTable({ rows, query }: { rows: TableRow[]; query: string }) {
  const [expanded, setExpanded] = useState(false)
  const [focusCell, setFocusCell] = useState<{ row: number; cell: number } | null>(null)
  const scrollerRef = useRef<HTMLDivElement>(null)
  const bodyRef = useRef<HTMLTableSectionElement>(null)
  const { state, copy } = useCopy()
  // The table speaks about itself in the same words an answer does: one act, one feedback.
  const notice =
    state === 'failed' ? 'Не удалось скопировать' : state === 'copied' ? 'Скопировано' : ''

  const { header, body } = splitHeader(rows)
  const columns = cellColumns(rows)
  // `body` is the table minus its header row: eight body rows is the most a cut table
  // shows, and a ninth is what the button is for.
  const tall = body.length > CUT_ROWS
  const cut = tall && !expanded
  /** The clip ends on a row boundary; `null` means the table stands whole. */
  const clip = useRowClip(bodyRef, `${rows.length}:${expanded}`, CUT_ROWS)
  /** A cut table says so: the last row is not the end of the table. */
  const more = useMoreBelow(scrollerRef, `${rows.length}:${expanded}:${clip}`)
  // The rows past the cut are the rows the reader cannot see: counted from the data, not
  // guessed from the box, so the button and the table cannot disagree.
  const hidden = cut ? Math.max(0, body.length - CUT_ROWS) : 0

  if (rows.length === 0) return null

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
      `${sheetName(caption(header, body))}.xlsx`,
    )
  }

  return (
    // One control per table instead of a row of them: a document with ninety-nine tables
    // used to put three buttons above each, inside the text the reader came for. The menu
    // keeps the same actions one click away and out of the reading flow.
    <div className="my-3 min-w-0" data-table="true">
      <div className="mb-1 flex items-center justify-end gap-2">
        {notice ? (
          <span role="status" className="mr-auto pl-1 font-mono text-caption text-ink-faint">
            {notice}
          </span>
        ) : null}
        <ActionsMenu
          label="Действия с таблицей"
          items={[
            { label: 'Копировать как текст', onSelect: () => void copy(toTsv(rows)) },
            // Markdown is the format a person pastes into a note or a ticket: it keeps the
            // columns, and the browser has no table in the clipboard. `toMarkdown` was
            // written and tested with the two exporters above and then never reached a
            // reader - an unpromised format is a dead one (ADR-0098).
            {
              label: 'Копировать как Markdown',
              onSelect: () => void copy(toMarkdown(rows)),
            },
            { label: 'Скачать CSV', onSelect: downloadCsv },
            { label: 'Скачать Excel', onSelect: downloadXlsx },
            // Reading a value on a phone means carrying it into a message, not retyping it
            // from a screenshot. The mode is in the menu because a table of ninety cells
            // must not carry ninety controls; the chosen cell is the only one that grows one.
            {
              label: 'Выбрать ячейку для копирования',
              onSelect: () => setFocusCell({ row: 0, cell: 0 }),
            },
            ...(tall
              ? [
                  {
                    label: expanded ? 'Свернуть таблицу' : 'Показать всю таблицу',
                    onSelect: () => setExpanded((value) => !value),
                  },
                ]
              : []),
          ]}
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
        } ${cut && more ? 'scroll-shade' : ''}`}
        // A clip that ends between two rows, not inside one.
        style={cut && clip ? { maxHeight: `${clip}px` } : undefined}
      >
        {/* boundary-allow: WB03 ADR-0067 */}
        <table
          className="numeric w-full border-collapse text-left text-body"
          data-expanded={expanded ? 'true' : undefined}
        >
          {/* A table is announced with its name: "таблица" alone is a shape, not a place in
              the document. The columns come from the header row the reader can see. */}
          <caption className="sr-only">
            {`Таблица: ${caption(header, body)}${tall ? ', показаны не все строки' : ''}`}
          </caption>
          {header ? (
            <thead className="sticky top-0 z-10 bg-paper">
              {/* boundary-allow: WB03 ADR-0067 */}
              <tr>
                {header.cells.map((cell, index) => (
                  <th
                    key={index}
                    scope={scopeOf(cell, 0, columns[0]?.[index] ?? index) ?? 'col'}
                    colSpan={cell.colspan}
                    rowSpan={cell.rowspan}
                    className={numericClass(
                      'rule-label border-b border-rule px-3 py-2 align-top',
                      cell.text,
                    )}
                  >
                    <span className={cellText(cell.text)}>
                      <Text value={cell.text} query={query} />
                    </span>
                  </th>
                ))}
                {/* boundary-allow: WB03 ADR-0067 */}
              </tr>
            </thead>
          ) : null}
          <tbody ref={bodyRef} className="divide-y divide-rule/70">
            {body.map((row, rowIndex) => (
              /* boundary-allow: WB03 ADR-0067 */ <tr key={rowIndex} className="align-top">
                {row.cells.map((cell, cellIndex) => {
                  const column = columns[(header ? 1 : 0) + rowIndex]?.[cellIndex] ?? cellIndex
                  const address = `${rowIndex}-${cellIndex}`
                  const tagged = focusCell?.row === rowIndex && focusCell.cell === cellIndex
                  const scope = scopeOf(cell, rowIndex + (header ? 1 : 0), column)
                  const Tag = scope ? 'th' : 'td'
                  return (
                    /* boundary-allow: WB03 ADR-0067 */ <Tag
                      key={cellIndex}
                      scope={scope}
                      colSpan={cell.colspan}
                      rowSpan={cell.rowspan}
                      data-cell={address}
                      className={numericClass('px-3 py-2', cell.text)}
                    >
                      <span className={cellText(cell.text)}>
                        <Text value={cell.text} query={query} />
                      </span>
                      {/* A tap on a cell picks it out and offers to copy it: reading a value
                          on a phone means copying it into a message, not retyping it from a
                          screenshot. The button appears only for the cell the reader chose,
                          so a table of ninety cells does not carry ninety controls. */}
                      {tagged ? (
                        <span className="mt-1 flex items-center gap-2">
                          <button
                            type="button"
                            data-copy-cell={address}
                            onClick={() => void copy(cell.text)}
                            className="min-h-11 rounded-control border border-rule px-2 font-mono text-caption text-ink-soft md:min-h-7"
                          >
                            Копировать
                          </button>
                          <CloseButton label="Снять выбор" onClick={() => setFocusCell(null)} />
                        </span>
                      ) : null}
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
          {expanded
            ? `Все ${rows.length} ${plural(rows.length, 'строка', 'строки', 'строк')} на экране`
            : `Показано ${Math.min(CUT_ROWS, body.length) + (header ? 1 : 0)} из ${rows.length}`}
        </p>
      ) : null}
      {/* Which value is about to be copied, said out loud: the button is inside the cell it
          belongs to, and a reader using a screen reader arrives at it from the cell's text. */}
      {focusCell ? (
        <p role="status" className="mt-1 font-mono text-caption text-ink-faint">
          Ячейка {focusCell.row + 1}·{focusCell.cell + 1}
        </p>
      ) : null}
    </div>
  )
}
