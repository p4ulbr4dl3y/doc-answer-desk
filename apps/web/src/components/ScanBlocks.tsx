import { useMemo, useState, type KeyboardEvent, type RefObject } from 'react'

import type { PageBlock } from '@/api/types'
import type { FractionRect } from '@/lib/bbox'
import { BLOCK_TYPE_WORD } from '@/lib/corrections'
import { blockReads } from '@/lib/document'

/** One block where it stands on the page, in page fractions. */
export type ScanBox = { block: PageBlock; rect: FractionRect }

/**
 * The OCR geometry drawn over the scan: one transparent box per block, plus the rectangle a
 * reader is drawing or has already had read.
 *
 * The boxes are a layer of their own because they are the scan's only keyboard surface. A
 * page of forty blocks is forty tab stops if each one is a stop, so the layer keeps a single
 * one: Tab lands on a box, the arrows walk the page, and Enter pins the block the reader is
 * standing on. Without this a reader without a pointer could only hover a block, which is to
 * say could not open one at all.
 *
 * Hover is drawn from pointer events alone: a pointer entering a box is the same event on a
 * mouse, a pen and a finger, and the mouse events that used to stand beside them were a second
 * copy of the same three handlers.
 */
export function ScanBlocks({
  boxes,
  active,
  pinnedId = null,
  hoveredId = null,
  drag = false,
  dragged = null,
  selected = null,
  firstActive,
  activeRef,
  didDragRef,
  tooltips = true,
  onPick,
  onHover,
  onLeave,
}: {
  boxes: readonly ScanBox[]
  /** The blocks a citation named: outlined, and the page scrolls to the first of them. */
  active: ReadonlySet<string>
  pinnedId?: string | null
  hoveredId?: string | null
  /** A region is being drawn: no hover, no pointer cursor, no tooltip. */
  drag?: boolean
  dragged?: FractionRect | null
  selected?: FractionRect | null
  firstActive?: string | undefined
  activeRef?: RefObject<SVGRectElement | null> | undefined
  /** A drag that just ended must not also count as a click on the box under it. */
  didDragRef?: RefObject<boolean> | undefined
  /** Tooltips stand aside while a popover is open or a region is being drawn. */
  tooltips?: boolean
  onPick: (box: ScanBox) => void
  onHover: (block: PageBlock, at: { x: number; y: number }) => void
  onLeave: () => void
}) {
  // The one box Tab reaches. It moves with the reader, so the page has a single stop however
  // many blocks stand on it.
  const [at, setAt] = useState(0)
  const ids = useMemo(() => boxes.map(({ block }) => block.block_id), [boxes])
  const stop = Math.min(at, Math.max(0, ids.length - 1))

  function move(to: number) {
    const index = Math.min(Math.max(0, to), ids.length - 1)
    const id = ids[index]
    if (!id) return
    setAt(index)
    // The boxes are the page's own elements, so the one the reader walked to is the one the
    // page already drew: no second copy of the geometry to keep in step.
    document.getElementById(`block-${id}`)?.focus()
  }

  function onKeyDown(event: KeyboardEvent<SVGRectElement>, index: number, box: ScanBox) {
    switch (event.key) {
      case 'Enter':
      case ' ':
        event.preventDefault()
        onPick(box)
        return
      case 'ArrowRight':
      case 'ArrowDown':
        event.preventDefault()
        move(index + 1)
        return
      case 'ArrowLeft':
      case 'ArrowUp':
        event.preventDefault()
        move(index - 1)
        return
      case 'Home':
        event.preventDefault()
        move(0)
        return
      case 'End':
        event.preventDefault()
        move(ids.length - 1)
        return
      default:
        return
    }
  }

  return (
    <svg
      viewBox="0 0 1 1"
      preserveAspectRatio="none"
      role="group"
      aria-label="Распознанный текст на странице"
      data-scan-blocks="true"
      className="absolute inset-0 h-full w-full"
    >
      {boxes.map(({ block, rect }, index) => {
        const highlighted = active.has(block.block_id)
        const isPinned = pinnedId === block.block_id
        // A stale hover survives the switch into selecting (the pointer is still over the
        // same line), so the guard is on the mode, not on the state.
        const underCursor = !drag && (hoveredId === block.block_id || isPinned)
        const reading = blockReads(block).trim()
        return (
          <rect
            key={block.block_id}
            id={`block-${block.block_id}`}
            ref={block.block_id === firstActive ? activeRef : undefined}
            x={rect.x}
            y={rect.y}
            width={rect.width}
            height={rect.height}
            // A box is a control: it opens the block, and the keyboard reaches it like one.
            role="button"
            tabIndex={index === stop ? 0 : -1}
            aria-label={reading || BLOCK_TYPE_WORD[block.type] || block.type}
            aria-expanded={isPinned}
            data-scan-block="true"
            data-block-id={block.block_id}
            data-active={highlighted ? 'true' : undefined}
            fill={
              highlighted || isPinned
                ? 'var(--color-scan-active)'
                : underCursor
                  ? 'var(--color-scan-hover)'
                  : 'transparent'
            }
            stroke={
              highlighted || isPinned
                ? 'var(--color-scan-edge)'
                : underCursor
                  ? 'var(--color-scan-hint)'
                  : 'transparent'
            }
            strokeWidth={highlighted || isPinned ? 2 : 1}
            vectorEffect="non-scaling-stroke"
            style={{ pointerEvents: 'all' }}
            className={drag ? undefined : 'cursor-pointer'}
            onClick={(event) => {
              if (drag || didDragRef?.current) return
              event.stopPropagation()
              onPick({ block, rect })
            }}
            onKeyDown={(event) => onKeyDown(event, index, { block, rect })}
            onFocus={() => setAt(index)}
            onPointerEnter={(event) => {
              if (!tooltips) return
              onHover(block, { x: event.clientX, y: event.clientY })
            }}
            onPointerMove={(event) => {
              if (!tooltips) return
              onHover(block, { x: event.clientX, y: event.clientY })
            }}
            onPointerLeave={onLeave}
          />
        )
      })}
      {dragged && dragged.width > 0 && dragged.height > 0 ? (
        <rect
          data-region-drag="true"
          x={dragged.x}
          y={dragged.y}
          width={dragged.width}
          height={dragged.height}
          fill="var(--color-scan-active)"
          stroke="var(--color-scan-edge)"
          strokeDasharray="4 3"
          strokeWidth={1}
          vectorEffect="non-scaling-stroke"
          className="pointer-events-none"
        />
      ) : null}
      {selected && !dragged ? (
        <rect
          data-region-box="true"
          x={selected.x}
          y={selected.y}
          width={selected.width}
          height={selected.height}
          fill="none"
          stroke="var(--color-scan-edge)"
          strokeDasharray="4 3"
          strokeWidth={1.5}
          vectorEffect="non-scaling-stroke"
          className="pointer-events-none"
        />
      ) : null}
    </svg>
  )
}
