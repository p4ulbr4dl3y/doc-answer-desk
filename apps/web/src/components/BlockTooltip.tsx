import { createPortal } from 'react-dom'

import type { PageBlock } from '@/api/types'
import { BLOCK_TYPE_WORD } from '@/lib/corrections'
import { blockHead, blockReads } from '@/lib/document'
import { plural } from '@/lib/format'
import { hasHeaderRow, pageTable } from '@/lib/page-table'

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
 * the edge the pointer is near, so it never rides off the screen.
 */
export function BlockTooltip({ block, at }: { block: PageBlock; at: { x: number; y: number } }) {
  const windowWidth = typeof window !== 'undefined' ? window.innerWidth : 1024
  const windowHeight = typeof window !== 'undefined' ? window.innerHeight : 768
  const toLeft = at.x > windowWidth * 0.65
  const above = at.y > windowHeight * 0.7

  // A table is wider than a paragraph: the box has to hold two columns of headings before
  // it wraps them into a word per line.
  const table = block.type === 'table' ? block.tables?.[0] : undefined
  const rows = table ? pageTable(table) : []
  // A parsed table always keeps one non-empty row; an empty grid is a table the parser did
  // not split, and it is drawn as text like any other block (ADR-0112).
  const grid = rows.length > 0
  const body = grid && hasHeaderRow(rows) ? rows.length - 1 : rows.length
  const columns = rows.reduce((widest, row) => Math.max(widest, row.cells.length), 0)

  return createPortal(
    <div
      role="tooltip"
      data-block-tooltip="true"
      className={`pointer-events-none fixed z-50 ${
        grid ? 'max-w-[min(92vw,36rem)]' : 'max-w-sm'
      } rounded-control border border-rule-strong bg-sheet p-2.5 text-caption text-ink shadow-pop transition-opacity duration-75 animate-fade-in`}
      style={{
        left: toLeft ? undefined : `${at.x + 14}px`,
        right: toLeft ? `${windowWidth - at.x + 14}px` : undefined,
        top: above ? undefined : `${at.y + 14}px`,
        bottom: above ? `${windowHeight - at.y + 14}px` : undefined,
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
        <TablePreview rows={rows} className="text-small" />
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
