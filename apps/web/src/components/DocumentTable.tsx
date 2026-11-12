import { useRef, useState } from 'react'

import { useCopy } from '@/hooks/useCopy'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import type { TableRow } from '@/lib/document'
import { plural } from '@/lib/format'
import { toCsv, toMarkdown, toTsv } from '@/lib/table'

import { ActionsMenu } from './ActionsMenu'
import { Button } from './ui'
import { Text } from './Marker'

/** A cell short enough to be a label or a number, and not prose. */
const SHORT_CELL = 24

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

/** A cell that is only a number, so it can be read down its column. */
function numericCell(text: string): boolean {
  return /^[\d\s.,%−-]+$/.test(text.trim())
}

export function DocumentTable({ rows, query }: { rows: TableRow[]; query: string }) {
  const [expanded, setExpanded] = useState(false)
  const scrollerRef = useRef<HTMLDivElement>(null)
  const { state, copy } = useCopy()
  // The table speaks about itself in the same words an answer does: one act, one feedback.
  const notice =
    state === 'failed' ? 'Не удалось скопировать' : state === 'copied' ? 'Скопировано' : ''
  const head = rows[0]
  /** A cut table says so: the last row is not the end of the table. */
  const more = useMoreBelow(scrollerRef, `${rows.length}:${expanded}`)
  if (!head) return null
  const body = rows.slice(1)
  // The core parsed the table and kept the declared header flags; nothing to infer.
  const header = rows.length > 1 && head.header
  const long = rows.length > 6
  const cut = long && !expanded

  function download(text: string, name: string, type: string) {
    const blob = new Blob([text], { type })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = name
    link.rel = 'noopener'
    link.click()
    URL.revokeObjectURL(url)
  }

  function downloadCsv() {
    download(toCsv(rows), 'таблица.csv', 'text/csv;charset=utf-8')
  }

  return (
    // One control per table instead of a row of them: a document with ninety-nine tables
    // used to put three buttons above each, inside the text the reader came for. The menu
    // keeps the same actions one click away and out of the reading flow.
    <div className="my-3" data-table="true">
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
            ...(long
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
      {/* `.scroll-x` fades the edge that still hides columns; the sheet is the backdrop. */}
      <div
        ref={scrollerRef}
        className={`scroll-x overflow-x-auto border border-rule ${
          cut ? 'max-h-80 overflow-y-auto' : ''
        } ${cut && more ? 'scroll-shade' : ''}`}
      >
        {/* boundary-allow: WB03 ADR-0067 */}
        <table className="numeric w-full border-collapse text-left text-body">
          {header ? (
            <thead className="bg-paper">
              {/* boundary-allow: WB03 ADR-0067 */}
              <tr>
                {head.cells.map((cell, index) => (
                  <th
                    key={index}
                    scope="col"
                    colSpan={cell.colspan}
                    rowSpan={cell.rowspan}
                    className={`rule-label border-b border-rule px-3 py-2 align-top ${
                      numericCell(cell.text) ? 'text-right' : ''
                    }`}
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
          <tbody className="divide-y divide-rule/70">
            {(header ? body : rows).map((row, rowIndex) => (
              /* boundary-allow: WB03 ADR-0067 */ <tr key={rowIndex} className="align-top">
                {row.cells.map((cell, cellIndex) => (
                  /* boundary-allow: WB03 ADR-0067 */ <td
                    key={cellIndex}
                    colSpan={cell.colspan}
                    rowSpan={cell.rowspan}
                    className={`numeric px-3 py-2 ${numericCell(cell.text) ? 'text-right' : ''}`}
                  >
                    <span className={cellText(cell.text)}>
                      <Text value={cell.text} query={query} />
                    </span>
                    {/* boundary-allow: WB03 ADR-0067 */}
                  </td>
                ))}
                {/* boundary-allow: WB03 ADR-0067 */}
              </tr>
            ))}
          </tbody>
          {/* boundary-allow: WB03 ADR-0067 */}
        </table>
      </div>
      {cut ? (
        <div className="mt-2 flex justify-center">
          <Button variant="ghost" size="sm" onClick={() => setExpanded(true)}>
            Показать все {rows.length} {plural(rows.length, 'строку', 'строки', 'строк')}
          </Button>
        </div>
      ) : null}
    </div>
  )
}
