import { useRef } from 'react'

import { plural } from '@/lib/format'
import type { TableCell, TableRow } from '@/lib/page-table'
import {
  addColumn,
  addRow,
  removeColumn,
  removeRow,
  setCell,
  tableProblem,
  toggleHeader,
} from '@/lib/table-edit'

import { Button } from './ui'

/**
 * A table corrected as a grid (ADR-0106).
 *
 * The block used to open as markup: to fix one number the person was shown
 * `<table><tr><td>120 000` and asked to type inside a tag. The stored table is data, and the
 * screen the reader came from draws it as a table - so the correction is a table too, made of
 * cells that can be typed in, rows that can be added, and a column that can be dropped. The
 * markup comes back at the end, written by `tableMarkup`, because markup is what the server
 * reads to rebuild the block's tables.
 *
 * The grid is drawn as a grid of fields and not as a `<table>`: a table is a document, and
 * this is a form. The two are announced the same way (ARIA's own table roles) and drawn
 * differently - a column here is a track that lines the fields up, including the buttons that
 * add and drop one.
 *
 * Spans are kept, not edited: a merge is the document's own layout, and merging and splitting
 * are a tool this screen does not have. A column is therefore added beside a cell rather than
 * inside a merge, and a span over a removed row or column is one shorter (`table-edit.ts`).
 */
export function TableEditor({
  rows,
  label,
  onChange,
}: {
  rows: TableRow[]
  /** Names the grid for a screen reader: "Таблица блока 4". */
  label: string
  onChange: (rows: TableRow[]) => void
}) {
  const root = useRef<HTMLDivElement>(null)
  const problem = tableProblem(rows)
  const header = rows[0]?.header ?? false
  const widest = Math.max(1, ...rows.map((row) => row.cells.length))
  // The row's number, one track per column, and the row's own buttons: every row of the grid
  // is drawn with the same tracks, so the fields line up the way the table's columns do.
  const columns = { gridTemplateColumns: `1.5rem repeat(${widest}, minmax(0, 1fr)) 3.5rem` }

  /** The cell under the one that was left: Enter moves down, the way a table is filled in. */
  function down(event: React.KeyboardEvent, row: number, cell: number) {
    if (event.key !== 'Enter') return
    const field = root.current?.querySelector<HTMLElement>(`[data-edit="${row + 1}-${cell}"]`)
    if (!field) return
    event.preventDefault()
    field.focus()
  }

  return (
    <div ref={root} className="space-y-1.5" data-table-editor>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="rule-label">Таблица</span>
        <Button
          variant="ghost"
          size="sm"
          aria-pressed={header}
          onClick={() => onChange(toggleHeader(rows))}
        >
          {header ? 'Шапка есть' : 'Шапки нет'}
        </Button>
        <Button
          variant="ghost"
          size="sm"
          aria-label="Добавить строку"
          onClick={() => onChange(addRow(rows, rows.length - 1))}
        >
          + строка
        </Button>
        <Button
          variant="ghost"
          size="sm"
          aria-label="Добавить столбец"
          onClick={() => onChange(addColumn(rows, widest - 1))}
        >
          + столбец
        </Button>
      </div>

      {/* The buttons stand over the columns they change, in the column's own track. */}
      <div className="grid items-center gap-1" style={columns}>
        <span />
        {Array.from({ length: widest }, (_, at) => (
          <span key={at} className="flex items-center justify-center gap-1">
            <Button
              variant="ghost"
              size="sm"
              aria-label={`Добавить столбец после ${at + 1}`}
              onClick={() => onChange(addColumn(rows, at))}
            >
              +
            </Button>
            <Button
              variant="ghost"
              size="sm"
              disabled={widest <= 1}
              aria-label={`Удалить столбец ${at + 1}`}
              onClick={() => onChange(removeColumn(rows, at))}
            >
              −
            </Button>
          </span>
        ))}
        <span />
      </div>

      <div role="table" aria-label={label} className="space-y-1">
        {rows.map((row, index) => (
          <div key={index} role="row" className="grid items-stretch gap-1" style={columns}>
            <div role="cell" className="pt-1.5 text-right font-mono text-caption text-ink-faint">
              <span className="numeric">{index + 1}</span>
            </div>
            {row.cells.map((cell, at) => (
              <div key={at} role="cell" className="border border-rule bg-sheet">
                <textarea
                  rows={1}
                  value={cell.text}
                  data-edit={`${index}-${at}`}
                  aria-label={`${label}: строка ${index + 1}, столбец ${at + 1}`}
                  onKeyDown={(event) => down(event, index, at)}
                  onChange={(event) => onChange(setCell(rows, index, at, event.target.value))}
                  className={`field field-sizing-content min-h-8 resize-none rounded-none border-0 px-1.5 text-body ${
                    cell.header ? 'font-medium' : ''
                  }`}
                />
                <CellSpans cell={cell} />
              </div>
            ))}
            <div role="cell" className="flex items-start">
              <Button
                variant="ghost"
                size="sm"
                aria-label={`Добавить строку после ${index + 1}`}
                onClick={() => onChange(addRow(rows, index))}
              >
                +
              </Button>
              <Button
                variant="ghost"
                size="sm"
                disabled={rows.length <= 1}
                aria-label={`Удалить строку ${index + 1}`}
                onClick={() => onChange(removeRow(rows, index))}
              >
                ×
              </Button>
            </div>
          </div>
        ))}
      </div>

      {problem ? (
        <p className="text-caption text-rust" data-table-problem>
          {problem}
        </p>
      ) : null}
    </div>
  )
}

/** What a cell covers, where it covers more than itself: the merge a reader must not lose. */
function CellSpans({ cell }: { cell: TableCell }) {
  if (cell.colspan <= 1 && cell.rowspan <= 1) return null
  const wide =
    cell.colspan > 1
      ? `${cell.colspan} ${plural(cell.colspan, 'столбец', 'столбца', 'столбцов')}`
      : ''
  const tall =
    cell.rowspan > 1 ? `${cell.rowspan} ${plural(cell.rowspan, 'строка', 'строки', 'строк')}` : ''
  return (
    <span className="block px-1 pb-0.5 font-mono text-caption text-ink-faint">
      объединено: {[wide, tall].filter(Boolean).join(' и ')}
    </span>
  )
}
