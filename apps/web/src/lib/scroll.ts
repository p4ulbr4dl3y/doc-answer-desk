/**
 * How a programmatic jump should move.
 *
 * Smooth scrolling is motion, and a reader who asked the system for less motion meant this
 * scroll too. An environment without the query — a test, a server render — gets the
 * instant move rather than a guess about the reader's preference.
 */
export function scrollBehavior(): ScrollBehavior {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return 'auto'
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
}

/**
 * Whether a box is hiding something under its bottom edge.
 *
 * The source panel and the question index both hold more than they show, and a cut word at
 * the edge looks like a rendering bug unless the box admits it. The scrollbar does not admit
 * it: on a Mac it is an overlay that appears only while the wheel is moving.
 */

export type ScrollBox = {
  scrollTop: number
  clientHeight: number
  scrollHeight: number
}

/**
 * True while there is text under the bottom edge.
 *
 * A couple of pixels of slack, because a fractional device pixel ratio rounds the three
 * numbers differently and a box that fits exactly must not claim to be cut.
 */
export function moreBelow(box: ScrollBox, slack = 2): boolean {
  return box.scrollHeight - box.clientHeight - box.scrollTop > slack
}

/**
 * The smallest scroll that brings a row inside its box, in window coordinates.
 *
 * `scrollIntoView` would do it in one call and take the page with it; the index has to
 * follow the reader without moving what the reader is reading.
 */
export function revealInBox(
  box: { top: number; bottom: number },
  row: { top: number; bottom: number },
  scrollTop: number,
  margin = 4,
): number {
  if (row.top < box.top) return scrollTop + row.top - box.top - margin
  if (row.bottom > box.bottom) return scrollTop + row.bottom - box.bottom + margin
  return scrollTop
}

/** How close to the last pixel still counts as reading the end of the dialogue. */
export const FOLLOW_SLACK = 160

/** Whether a reader at this position is near enough to the end to be carried by new text. */
export function atEnd(
  scrollY: number,
  scrollHeight: number,
  viewportHeight: number,
  slack = FOLLOW_SLACK,
): boolean {
  return scrollHeight - scrollY - viewportHeight < slack
}

/**
 * Whether the dialogue should pull the reader to its end, decided on the first page.
 *
 * A reload restores the reader to the place they were in, and that place is theirs: the
 * answer that lands afterwards must not take it away. Only a reader already at the top —
 * a fresh dialogue, or a page the browser has not scrolled yet — is carried to the end.
 */
export function followOnLoad(
  scrollY: number,
  scrollHeight: number,
  viewportHeight: number,
  slack = FOLLOW_SLACK,
): boolean {
  if (scrollY <= 0) return true
  return atEnd(scrollY, scrollHeight, viewportHeight, slack)
}
