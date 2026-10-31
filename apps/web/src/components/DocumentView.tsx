import { Fragment } from 'react'

import type { Block, TableRow } from '@/lib/document'
import { highlight } from '@/lib/document'

function Text({ value, query }: { value: string; query: string }) {
  const segments = highlight(value, query)
  return (
    <>
      {segments.map((segment, index) =>
        segment.hit ? (
          <mark key={index} data-hit="true" className="rounded bg-amber-200 px-0.5 text-inherit">
            {segment.text}
          </mark>
        ) : (
          <Fragment key={index}>{segment.text}</Fragment>
        ),
      )}
    </>
  )
}

function isHeaderRow(row: TableRow): boolean {
  if (row.header) return true
  // OCR writes a header as `<td>` too, so the tag alone cannot say. Captions carry words;
  // a data row starts with a number (an id, a coordinate, a year). A store that parses
  // tables keeps the declared `header` flag, which wins over either heuristic.
  if (row.cells.length > 0 && row.cells.every((cell) => cell.header)) return true
  if (row.cells.length < 2) return false
  return row.cells.every((cell) => !/^[\d±]/.test(cell.text))
}

function Table({ rows, query }: { rows: TableRow[]; query: string }) {
  const head = rows[0]
  if (!head) return null
  const body = rows.slice(1)
  const header = rows.length > 1 && isHeaderRow(head)
  return (
    <div className="my-3 overflow-x-auto rounded-lg border border-neutral-200">
      <table className="w-full border-collapse text-left text-sm">
        {header ? (
          <thead className="bg-neutral-50">
            <tr>
              {head.cells.map((cell, index) => (
                <th
                  key={index}
                  scope="col"
                  colSpan={cell.colspan}
                  rowSpan={cell.rowspan}
                  className="border-b border-neutral-200 px-3 py-2 align-top text-xs font-semibold text-neutral-700"
                >
                  <span className="whitespace-pre-line break-words">
                    <Text value={cell.text} query={query} />
                  </span>
                </th>
              ))}
            </tr>
          </thead>
        ) : null}
        <tbody className="divide-y divide-neutral-100">
          {(header ? body : rows).map((row, rowIndex) => (
            <tr key={rowIndex} className="align-top">
              {row.cells.map((cell, cellIndex) => (
                <td
                  key={cellIndex}
                  colSpan={cell.colspan}
                  rowSpan={cell.rowspan}
                  className="border-r border-neutral-100 px-3 py-2 last:border-r-0"
                >
                  <span className="whitespace-pre-line break-words">
                    <Text value={cell.text} query={query} />
                  </span>
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** A scanned page, read as a page: headings, paragraphs and real tables. */
export function DocumentView({ blocks, query }: { blocks: Block[]; query: string }) {
  return (
    <div className="space-y-3">
      {blocks.map((block, index) => {
        if (block.kind === 'heading') {
          return (
            <h3 key={index} className="pt-2 text-base font-semibold text-neutral-900">
              <Text value={block.text} query={query} />
            </h3>
          )
        }
        if (block.kind === 'table') {
          return <Table key={index} rows={block.rows} query={query} />
        }
        return (
          <p key={index} className="prose-text break-words">
            <Text value={block.text} query={query} />
          </p>
        )
      })}
    </div>
  )
}
