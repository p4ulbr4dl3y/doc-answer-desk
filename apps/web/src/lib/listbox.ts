/**
 * The one list cursor. A popover that picks a row is the same gesture in the command
 * palette and in the document picker, so the same row looks active in both and the same
 * keys move it. Two implementations of one cursor drift apart on the day only one of them
 * is fixed (`docs/DESIGN.md`, §14).
 */

/**
 * The row's frame: square, one hairline on the left where the cursor sits. Padding belongs
 * to the caller — a palette row is wider than a picker row.
 */
export const OPTION_BASE =
  'flex w-full min-w-0 items-center gap-3 border-l-2 text-left transition-colors'

/**
 * "Here now" is the marker's job, not a tint of the rule: at `rule/60` the cursor sat at
 * ~1.05:1 against the dark sheet, which is the same as having no cursor (`§5`).
 *
 * A row that can carry the marker takes no surface under the pointer either. The hover
 * tint is not weaker than the mark in both themes — in the light theme `rule/40` measures
 * 1.13:1 on the paper where the marker's own fill is 1.03:1 — so a hovered row would read
 * stronger than the one the reader is actually in, and the mark would be the lie. Ink is
 * the whole hover here; the palettes also move the cursor to the row under the pointer, so
 * a tint would be a second answer to a question already answered.
 */
export const OPTION_HOVER = 'can-hover:text-ink'

export function optionTone(active: boolean): string {
  return active
    ? 'border-marker bg-marker-soft/60 text-ink'
    : `border-transparent text-ink-soft ${OPTION_HOVER}`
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

/** The cursor is useless off screen: an arrow past the fold brings the row back. */
export function revealOption(id: string | undefined): void {
  if (!id) return
  document.getElementById(id)?.scrollIntoView({ block: 'nearest' })
}
