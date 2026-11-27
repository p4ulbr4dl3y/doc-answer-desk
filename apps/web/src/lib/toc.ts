/**
 * The dialogue's table of contents has one job beyond listing the questions: saying which
 * one the reader is in. A list of links without that is a map without "you are here".
 *
 * The reader is «in» a question once its turn has crossed the line they are reading from.
 * The line is not the top of the window — a turn that sits under the sticky header has not
 * been reached yet — but it is not the bottom either: a third of the way down is roughly
 * where the eye is, so a question that has only just entered the screen at the top does not
 * claim the reader while the previous answer fills the rest of it.
 */
export const ACTIVE_LINE = 112

/** Where the reading line falls in a window of this height, never above the header. */
export function readingLine(viewportHeight: number): number {
  return Math.max(ACTIVE_LINE, Math.round(viewportHeight / 3))
}

export type Anchor = {
  /** The turn's sequence number, as the journal records it. */
  seq: number
  /** Where the turn starts, in window coordinates. */
  top: number
}

/**
 * The last question whose turn is above the line, or `null` before the first one.
 *
 * `anchors` must arrive in document order — that order is the truth, not the numbers:
 * `pickActive` never sorts, so a page that renders turns out of order is visible as a bug
 * instead of being quietly repaired into a wrong answer.
 */
export function pickActive(anchors: readonly Anchor[], line: number = ACTIVE_LINE): number | null {
  let active: number | null = null
  for (const anchor of anchors) {
    if (anchor.top <= line) active = anchor.seq
  }
  return active
}

/**
 * An index is a map, and a map is worth its margin only when the territory is bigger than
 * the window. One or two questions is not a map: jumping between two questions is trivial,
 * and the index repeats what is already visible.
 *
 * Five turns never fit — in this design a turn is an answer plus its sources, and five of
 * them run past any screen. Three and four is where counting proves nothing: short exchanges
 * fit on one screen and the index repeats what is already visible, while long answers
 * do not, and then jumping between them is the whole point. So the third and fourth question
 * are decided by the window, not by the arithmetic.
 */
export const INDEX_MIN = 3
export const INDEX_MANY = 5

/** Whether a dialogue of `count` questions, `height` tall, earns its index. */
export function indexWorthIt(count: number, height: number, windowHeight: number): boolean {
  if (count < INDEX_MIN) return false
  if (count >= INDEX_MANY) return true
  return height > windowHeight
}
