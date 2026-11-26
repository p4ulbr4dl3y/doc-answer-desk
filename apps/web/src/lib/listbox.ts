/**
 * The one list cursor. A popover that picks a row is the same gesture in the command
 * palette and in the document picker, so the same row looks active in both and the same
 * keys move it. Two implementations of one cursor drift apart on the day only one of them
 * is fixed (`docs/DESIGN.md`, §14).
 */

/**
 * The row's frame: rounded, matching popovers and action menus. Padding belongs
 * to the caller — a palette row is wider than a picker row.
 */
export const OPTION_BASE =
  'flex w-full min-w-0 items-center gap-3 rounded-control text-left transition-colors'

export const OPTION_HOVER = 'can-hover:bg-marker-soft/60 can-hover:text-ink'

export function optionTone(active: boolean): string {
  return active ? 'bg-marker-soft/60 text-ink' : `text-ink-soft ${OPTION_HOVER}`
}

/**
 * Arrows walk the list and stop at its ends. `-1` means nothing is active yet, and the
 * first arrow lands on the near end: a cursor on row one before the reader asked for one
 * turns a stray Enter into a choice they never made.
 */
export function nextIndex(index: number, step: number, length: number): number {
  if (length <= 0) return -1
  if (index < 0) return step > 0 ? 0 : length - 1
  return Math.min(Math.max(index + step, 0), length - 1)
}

/**
 * The cursor is useless off screen: an arrow past the fold brings the row back.
 *
 * The call is optional-chained because a test has no layout: jsdom's elements have no
 * `scrollIntoView`, and a suite about which row Enter takes is not a suite about scrolling.
 * `DocumentTable` guards the same way for the same reason.
 */
export function revealOption(id: string | undefined): void {
  if (!id) return
  document.getElementById(id)?.scrollIntoView?.({ block: 'nearest' })
}
