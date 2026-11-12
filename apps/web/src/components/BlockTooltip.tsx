import { createPortal } from 'react-dom'

import { BLOCK_TYPE_WORD } from '@/lib/corrections'

import { BlockReading } from './BlockReading'

/**
 * What a block says, under the cursor on a scan.
 *
 * The hover used to print the block's own text, and a table block's text is its stored
 * markup: the tooltip that exists to save the reader from hunting for the line showed them
 * `<table><tr><td>`. The server already sends the reader's version of the block
 * (`text_plain`), so the tooltip is a rendering of that decision, not a second one
 * (ADR-0098).
 *
 * It hangs on the cursor, not on the block: measured against the window, it opens away from
 * the edge the pointer is near, so it never rides off the screen.
 */
export function BlockTooltip({
  text,
  type,
  head = false,
  at,
}: {
  text: string
  type: string
  /** Whether the block is a table and its first line names its columns. */
  head?: boolean
  at: { x: number; y: number }
}) {
  const windowWidth = typeof window !== 'undefined' ? window.innerWidth : 1024
  const windowHeight = typeof window !== 'undefined' ? window.innerHeight : 768
  const toLeft = at.x > windowWidth * 0.65
  const above = at.y > windowHeight * 0.7
  return createPortal(
    <div
      role="tooltip"
      data-block-tooltip="true"
      className="pointer-events-none fixed z-50 max-w-sm rounded-control border border-rule-strong bg-sheet p-2.5 text-caption text-ink shadow-pop transition-opacity duration-75 animate-fade-in"
      style={{
        left: toLeft ? undefined : `${at.x + 14}px`,
        right: toLeft ? `${windowWidth - at.x + 14}px` : undefined,
        top: above ? undefined : `${at.y + 14}px`,
        bottom: above ? `${windowHeight - at.y + 14}px` : undefined,
      }}
    >
      <div className="mb-1.5 flex items-center justify-between gap-2 border-b border-rule pb-1">
        <span className="rule-label">{BLOCK_TYPE_WORD[type] ?? type}</span>
      </div>
      <BlockReading
        text={text}
        head={head}
        className="whitespace-pre-wrap break-words font-serif text-small leading-5 text-ink"
      />
    </div>,
    document.body,
  )
}

export default BlockTooltip
