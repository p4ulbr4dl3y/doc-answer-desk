import { useEffect, useMemo, useRef, useState } from 'react'

import { useCopy } from '@/hooks/useCopy'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import type { TableRow } from '@/lib/document'
import { plural } from '@/lib/format'
import {
  calculateTotals,
  formatTotal,
  parseNumericValue,
  tableGrid,
  toCsv,
  toJson,
  toMarkdown,
  toTsv,
} from '@/lib/table'

import { ActionsMenu } from './ActionsMenu'
import { CloseButton, Button } from './ui'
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
  const [fullscreen, setFullscreen] = useState(false)
  const [showFilter, setShowFilter] = useState(false)
  const [filterText, setFilterText] = useState('')
  const [showTotals, setShowTotals] = useState(false)
  const [sortCol, setSortCol] = useState<number | null>(null)
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc')

  const scrollerRef = useRef<HTMLDivElement>(null)
  const { state, copy } = useCopy()

  // The table speaks about itself in the same words an answer does: one act, one feedback.
  const notice =
    state === 'failed' ? 'Не удалось скопировать' : state === 'copied' ? 'Скопировано' : ''
  const head = rows[0]
  const body = rows.slice(1)
  // The core parsed the table and kept the declared header flags; nothing to infer.
  const header = rows.length > 1 && Boolean(head?.header)
  const bodyRows = header ? body : rows
  const long = rows.length > 6
  const cut = long && !expanded && !fullscreen

  const more = useMoreBelow(scrollerRef, `${rows.length}:${expanded}:${fullscreen}`)

  // Close fullscreen on Escape
  useEffect(() => {
    if (!fullscreen) return
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.stopPropagation()
        setFullscreen(false)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [fullscreen])

  function toggleSort(colIndex: number) {
    if (sortCol !== colIndex) {
      setSortCol(colIndex)
      setSortDir('asc')
    } else if (sortDir === 'asc') {
      setSortDir('desc')
    } else {
      setSortCol(null)
      setSortDir('asc')
    }
  }

  const filteredRows = useMemo(() => {
    const term = filterText.trim().toLowerCase()
    if (!term) return bodyRows
    return bodyRows.filter((row) =>
      row.cells.some((cell) => cell.text.toLowerCase().includes(term)),
    )
  }, [bodyRows, filterText])

  const displayRows = useMemo(() => {
    if (sortCol === null) return filteredRows
    return [...filteredRows].sort((rowA, rowB) => {
      const cellA = rowA.cells[sortCol]?.text ?? ''
      const cellB = rowB.cells[sortCol]?.text ?? ''
      const numA = parseNumericValue(cellA)
      const numB = parseNumericValue(cellB)
      if (numA !== null && numB !== null) {
        return sortDir === 'asc' ? numA - numB : numB - numA
      }
      return sortDir === 'asc'
        ? cellA.localeCompare(cellB, 'ru', { numeric: true })
        : cellB.localeCompare(cellA, 'ru', { numeric: true })
    })
  }, [filteredRows, sortCol, sortDir])

  const totals = useMemo(() => {
    if (!showTotals) return []
    const grid = tableGrid(header && head ? [head, ...displayRows] : displayRows)
    return calculateTotals(grid, header)
  }, [showTotals, header, head, displayRows])

  function downloadCsv() {
    const blob = new Blob([toCsv(rows)], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = 'таблица.csv'
    link.rel = 'noopener'
    link.click()
    URL.revokeObjectURL(url)
  }

  if (!head) return null

  const activeQuery = filterText.trim() || query

  const tableBody = (
    <>
      <div className="mb-1 flex items-center justify-end gap-2">
        {notice ? (
          <span role="status" className="mr-auto pl-1 font-mono text-caption text-ink-faint">
            {notice}
          </span>
        ) : null}
        {fullscreen ? (
          <span className="mr-auto font-mono text-caption text-ink-faint">
            Таблица · {head.cells.length} {plural(head.cells.length, 'колонка', 'колонки', 'колонок')}
            , {displayRows.length} {plural(displayRows.length, 'строка', 'строки', 'строк')}
          </span>
        ) : null}
        <ActionsMenu
          label="Действия с таблицей"
          items={[
            { label: 'Копировать как текст', onSelect: () => void copy(toTsv(rows)) },
            { label: 'Копировать как Markdown', onSelect: () => void copy(toMarkdown(rows)) },
            { label: 'Копировать как JSON', onSelect: () => void copy(toJson(rows, header)) },
            { label: 'Скачать CSV', onSelect: downloadCsv },
            {
              label: fullscreen ? 'Свернуть окно' : 'На весь экран',
              onSelect: () => setFullscreen((value) => !value),
            },
            {
              label: showTotals ? 'Скрыть строку итогов' : 'Показать строку итогов',
              onSelect: () => setShowTotals((value) => !value),
            },
            {
              label: showFilter ? 'Скрыть поиск' : 'Поиск по таблице',
              onSelect: () => {
                setShowFilter((value) => {
                  if (value) setFilterText('')
                  return !value
                })
              },
            },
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
        {fullscreen ? (
          <CloseButton label="Закрыть полноэкранный режим" onClick={() => setFullscreen(false)} />
        ) : null}
      </div>

      {showFilter ? (
        <div className="mb-2 flex items-center gap-2 rounded-control border border-rule bg-sheet px-2.5 py-1 text-caption text-ink">
          <svg
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            className="size-3.5 shrink-0 text-ink-faint"
            aria-hidden="true"
          >
            <circle cx="7" cy="7" r="4.5" />
            <path d="M10.5 10.5 14 14" strokeLinecap="round" />
          </svg>
          <input
            type="text"
            value={filterText}
            onChange={(event) => setFilterText(event.target.value)}
            placeholder="Поиск по строкам таблицы..."
            className="w-full bg-transparent text-caption text-ink placeholder:text-ink-faint focus-visible:outline-none"
          />
          {filterText ? (
            <button
              type="button"
              onClick={() => setFilterText('')}
              className="shrink-0 font-mono text-caption text-ink-faint transition-colors can-hover:text-ink"
              title="Очистить"
              aria-label="Очистить поиск"
            >
              ×
            </button>
          ) : null}
          <span className="shrink-0 font-mono text-caption text-ink-faint">
            {displayRows.length} из {bodyRows.length}
          </span>
        </div>
      ) : null}

      <div
        ref={scrollerRef}
        className={`scroll-x overflow-x-auto border border-rule ${
          cut ? 'max-h-80 overflow-y-auto' : fullscreen ? 'max-h-[calc(88vh-8rem)] overflow-y-auto' : ''
        } ${cut && more ? 'scroll-shade' : ''}`}
      >
        {/* boundary-allow: WB03 ADR-0067 */}
        <table className="numeric w-full border-collapse text-left text-body">
          {header ? (
            <thead className="sticky top-0 z-10 bg-paper">
              {/* boundary-allow: WB03 ADR-0067 */}
              <tr>
                {head.cells.map((cell, index) => (
                  <th
                    key={index}
                    scope="col"
                    colSpan={cell.colspan}
                    rowSpan={cell.rowspan}
                    aria-sort={
                      sortCol === index
                        ? sortDir === 'asc'
                          ? 'ascending'
                          : 'descending'
                        : 'none'
                    }
                    className={`rule-label border-b border-rule p-0 align-top ${
                      numericCell(cell.text) ? 'text-right' : ''
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => toggleSort(index)}
                      title="Сортировать по этой колонке"
                      className={`flex w-full items-center gap-1.5 px-3 py-2 text-inherit font-inherit transition-colors can-hover:bg-rule/40 ${
                        numericCell(cell.text) ? 'justify-end' : 'justify-between'
                      }`}
                    >
                      <span className={cellText(cell.text)}>
                        <Text value={cell.text} query={activeQuery} />
                      </span>
                      <span
                        className={`font-mono text-caption shrink-0 transition-opacity ${
                          sortCol === index
                            ? 'text-ink opacity-100'
                            : 'text-ink-faint opacity-0 can-hover:opacity-60'
                        }`}
                        aria-hidden="true"
                      >
                        {sortCol === index ? (sortDir === 'asc' ? '▲' : '▼') : '⇅'}
                      </span>
                    </button>
                  </th>
                ))}
                {/* boundary-allow: WB03 ADR-0067 */}
              </tr>
            </thead>
          ) : null}
          <tbody className="divide-y divide-rule/70">
            {displayRows.map((row, rowIndex) => (
              /* boundary-allow: WB03 ADR-0067 */ <tr key={rowIndex} className="align-top">
                {row.cells.map((cell, cellIndex) => (
                  /* boundary-allow: WB03 ADR-0067 */ <td
                    key={cellIndex}
                    colSpan={cell.colspan}
                    rowSpan={cell.rowspan}
                    className={`numeric px-3 py-2 ${numericCell(cell.text) ? 'text-right' : ''}`}
                  >
                    <span className={cellText(cell.text)}>
                      <Text value={cell.text} query={activeQuery} />
                    </span>
                    {/* boundary-allow: WB03 ADR-0067 */}
                  </td>
                ))}
                {/* boundary-allow: WB03 ADR-0067 */}
              </tr>
            ))}
          </tbody>
          {showTotals ? (
            <tfoot className="border-t border-rule-strong bg-paper font-mono text-caption text-ink">
              {/* boundary-allow: WB03 ADR-0067 */}
              <tr>
                {head.cells.map((cell, index) => {
                  const colTotal = totals[index]
                  const isFirst = index === 0
                  return (
                    /* boundary-allow: WB03 ADR-0067 */ <td
                      key={index}
                      colSpan={cell.colspan}
                      className={`numeric px-3 py-2 ${
                        numericCell(cell.text) || colTotal ? 'text-right' : ''
                      }`}
                      title={
                        colTotal
                          ? `Среднее: ${formatTotal(colTotal.avg, colTotal.hasDecimals)} (по ${colTotal.count} ${plural(colTotal.count, 'значению', 'значениям', 'значениям')})`
                          : undefined
                      }
                    >
                      {colTotal ? (
                        <span>
                          {isFirst ? (
                            <span className="mr-1.5 font-sans text-ink-faint">Итого:</span>
                          ) : null}
                          {formatTotal(colTotal.sum, colTotal.hasDecimals)}
                        </span>
                      ) : isFirst ? (
                        <span className="font-sans text-ink-faint">Итого:</span>
                      ) : (
                        '—'
                      )}
                      {/* boundary-allow: WB03 ADR-0067 */}
                    </td>
                  )
                })}
                {/* boundary-allow: WB03 ADR-0067 */}
              </tr>
            </tfoot>
          ) : null}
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
    </>
  )

  return (
    <>
      <div className="my-3" data-table="true">
        {fullscreen ? (
          <div className="rounded-control border border-dashed border-rule p-4 text-center text-caption text-ink-faint">
            Таблица развернута на весь экран
          </div>
        ) : (
          tableBody
        )}
      </div>

      {fullscreen ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Таблица на весь экран"
          className="fixed inset-0 z-50 flex items-center justify-center bg-ink/25 p-4"
          onMouseDown={() => setFullscreen(false)}
        >
          <div
            className="relative flex max-h-[92vh] w-full max-w-6xl flex-col rounded-panel border border-rule-strong bg-sheet p-4 shadow-pop"
            onMouseDown={(event) => event.stopPropagation()}
          >
            {tableBody}
          </div>
        </div>
      ) : null}
    </>
  )
}
