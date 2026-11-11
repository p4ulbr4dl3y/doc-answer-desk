import type { Panel } from '@/lib/popover'
import { anchorOffset, coverOwnCard, roomAround, stickyTopInset } from '@/lib/popover'

/**
 * The distance from the composer's right edge to the trigger, so a popover lines up with the
 * control that opened it rather than with the edge of the card.
 */
export function offsetOf(node: HTMLButtonElement | null): number {
  const form = node?.closest('form')
  return anchorOffset(node, form ?? null)
}

/**
 * The distance from the composer's left edge to the trigger, so a left-aligned popover
 * lines up with the control that opened it.
 */
export function leftOffsetOf(node: HTMLButtonElement | null): number {
  const form = node?.closest('form')
  if (!node || !form) return 0
  return Math.max(
    0,
    Math.round(node.getBoundingClientRect().left - form.getBoundingClientRect().left),
  )
}

/** Which way a popover leaves the composer, and how much room it has there. */
export function roomAt(node: Element | null): Panel {
  const box = node?.closest('form')?.getBoundingClientRect()
  if (!box) return roomAround(null)
  // A chooser that cannot fit beside a tall card takes the card's place instead of half
  // leaving the window; and the sticky masthead is not room, it is chrome.
  const inset = stickyTopInset()
  return coverOwnCard(box, roomAround(box, undefined, inset), undefined, inset)
}
