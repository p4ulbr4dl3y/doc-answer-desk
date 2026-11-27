/**
 * What keeps the two panes of a comparison on the same passage.
 *
 * Text and scan have different heights, so proportional scrolling would not keep the same
 * passage together. The block id is the common coordinate: the text block under the reading
 * line names the box on the scan, and the box's own height carries the rest. None of this
 * needs React — it reads rectangles and sets `scrollTop` — so it lives here, where it can be
 * tested without a screen.
 */

/** The reading line is just under a pane's top edge. */
export const READING_LINE = 14

export type PaneName = 'text' | 'scan'

// The scroll event that follows our own assignment is indistinguishable from a user's
// scroll except by the position it carries, so the expected offset is what marks it.
export type ScrollGuard = { current: { pane: PaneName | null; top: number } }

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

/** Block tops grow in document order, so the reading line can be found by bisection. */
export function topBlockIndex(blocks: Element[], line: number): number {
  let low = 0
  let high = blocks.length - 1
  let found = 0
  while (low <= high) {
    const middle = (low + high) >> 1
    const block = blocks[middle]
    if ((block?.getBoundingClientRect().top ?? line) <= line) {
      found = middle
      low = middle + 1
    } else {
      high = middle - 1
    }
  }
  return found
}

/**
 * Move the target pane to the block the source pane is reading, and say which block it was.
 *
 * The block id is the common coordinate, but a text block can be a table or a line OCR kept
 * without geometry: the nearest block that exists on both sides is used instead of giving up
 * on the scroll.
 */
export function alignPanes(
  source: Element,
  target: Element,
  direction: 'back' | 'forward',
  targetName: PaneName,
  guard: ScrollGuard,
): string | null {
  const blocks = Array.from(source.querySelectorAll('[data-block-id]'))
  if (blocks.length === 0) return null
  const sourceLine = source.getBoundingClientRect().top + READING_LINE

  // The top of a pane is the top of the page. Aligning the first block there would scroll
  // the page's own margin away, so both panes simply start together.
  if (source.scrollTop <= 1) {
    if (target.scrollTop > 1) {
      target.scrollTop = 0
      guard.current = { pane: targetName, top: target.scrollTop }
    }
    return null
  }

  let index = topBlockIndex(blocks, sourceLine)
  // A gap between blocks can put the reading line below the block the bisection found;
  // the block that actually owns the line is the first one whose bottom is still ahead.
  while (index < blocks.length - 1) {
    const block = blocks[index]
    if (block && block.getBoundingClientRect().bottom > sourceLine) break
    index += 1
  }
  const order =
    direction === 'back'
      ? Array.from({ length: index + 1 }, (_, step) => index - step)
      : Array.from({ length: blocks.length - index }, (_, step) => index + step)

  const targetLine = target.getBoundingClientRect().top + READING_LINE
  for (const position of order) {
    const block = blocks[position]
    if (!block) continue
    const id = block.getAttribute('data-block-id')
    if (!id) continue
    const match = target.querySelector(`[data-block-id="${CSS.escape(id)}"]`)
    if (!match) continue
    const rect = block.getBoundingClientRect()
    const fraction = rect.height > 0 ? clamp((sourceLine - rect.top) / rect.height, 0, 1) : 0
    const matchRect = match.getBoundingClientRect()
    const delta = matchRect.top + fraction * matchRect.height - targetLine
    if (Math.abs(delta) > 1) {
      target.scrollTop += delta
      guard.current = { pane: targetName, top: target.scrollTop }
    }
    return id
  }
  return null
}

/** The first block the reading line has not passed: what a mode switch should keep. */
export function visibleBlockId(container: Element | null, line: number): string | null {
  if (!container) return null
  for (const block of container.querySelectorAll('[data-block-id]')) {
    if (block.getBoundingClientRect().bottom > line) {
      return block.getAttribute('data-block-id')
    }
  }
  return null
}
