import { useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

import type { PageBlock } from '@/api/types'
import { BLOCK_TYPE_WORD } from '@/lib/corrections'
import { blockHead, blockReads } from '@/lib/document'
import { plural } from '@/lib/format'
import { hasHeaderRow, pageTable, tableMeta } from '@/lib/page-table'
import { tooltipPosition } from '@/lib/popover'

import { BlockReading } from './BlockReading'
import { TablePreview } from './TablePreview'

/**
 * What a block says, under the cursor on a scan.
 *
 * The hover used to print the block's own text, and a table block's text is its stored
 * markup: the tooltip that exists to save the reader from hunting for the line showed them
 * `<table><tr><td>`. The server already sends the reader's version of the block
 * (`text_plain`), so the tooltip is a rendering of that decision, not a second one
 * (ADR-0098).
 *
 * A parsed table is drawn as the grid it is, not as its reader's text: the structure
 * already travels with the block (`BlockResponse.tables`), and a hover that prints
 * `| 1 · Сыр · 228` next to a click that opens the same table as a grid is two answers to
 * one question (ADR-0112). A block whose table the parser did not split keeps the text:
 * that is the honest boundary, not a fallback.
 *
 * It hangs on the cursor, not on the block: measured against the window, it opens away from
 * the edge the pointer is near and clamps to the viewport, so it never rides off the screen.
 */
export function BlockTooltip({ block, at }: { block: PageBlock; at: { x: number; y: number } }) {
  const boxRef = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState(() =>
    tooltipPosition(
      at,
      { width: 0, height: 0 },
      {
        width: typeof window !== 'undefined' ? window.innerWidth : 1024,
        height: typeof window !== 'undefined' ? window.innerHeight : 768,
      },
    ),
  )

  useLayoutEffect(() => {
    const el = boxRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const next = tooltipPosition(
      at,
      { width: rect.width, height: rect.height },
      { width: window.innerWidth, height: window.innerHeight },
    )
    setPos((prev) =>
      prev.left === next.left && prev.top === next.top && prev.maxHeight === next.maxHeight
        ? prev
        : next,
    )
  }, [at, block])

  // A table is wider than a paragraph: the box has to hold two columns of headings before
  // it wraps them into a word per line.
  const table = block.type === 'table' ? block.tables?.[0] : undefined
  const rows = table ? pageTable(table) : []
  const meta = table ? tableMeta(table) : undefined
  // A parsed table always keeps one non-empty row; an empty grid is a table the parser did
  // not split, and it is drawn as text like any other block (ADR-0112).
  const grid = rows.length > 0
  const body = grid && (meta?.hasHeader ?? hasHeaderRow(rows)) ? rows.length - 1 : rows.length
  const columns = rows.reduce((widest, row) => Math.max(widest, row.cells.length), 0)

  return createPortal(
    <div
      ref={boxRef}
      role="tooltip"
      data-block-tooltip="true"
      className={`pointer-events-none fixed z-50 overflow-y-auto ${
        grid ? 'min-w-[min(88vw,20rem)] max-w-[min(92vw,36rem)]' : 'max-w-sm'
      } rounded-control border border-rule-strong bg-sheet p-2.5 text-caption text-ink shadow-pop transition-opacity duration-75 animate-fade-in`}
      style={{
        left: pos.left,
        top: pos.top,
        maxHeight: pos.maxHeight,
      }}
    >
      <div className="mb-1.5 flex items-center justify-between gap-2 border-b border-rule pb-1">
        <span className="rule-label">{BLOCK_TYPE_WORD[block.type] ?? block.type}</span>
        {grid ? (
          <span className="numeric shrink-0 text-caption text-ink-faint">
            {columns} {plural(columns, 'колонка', 'колонки', 'колонок')} · {body}{' '}
            {plural(body, 'строка', 'строки', 'строк')}
          </span>
        ) : null}
      </div>
      {grid ? (
        <TablePreview rows={rows} meta={meta} className="text-small" />
      ) : (
        <BlockReading
          text={blockReads(block)}
          head={blockHead(block)}
          className="whitespace-pre-wrap break-words font-serif text-small leading-5 text-ink"
        />
      )}
    </div>,
    document.body,
  )
}

export default BlockTooltip
