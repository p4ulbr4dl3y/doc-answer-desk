/**
 * How tall the two panes of a comparison are.
 *
 * A split promises to show one page twice — the text and its scan — side by side for as
 * long as the reader is comparing them. A fraction of the viewport (`70dvh`) promises
 * nothing of the kind: it ignores how much room the head above took, so on a 900-pixel
 * window the page grew a hundred pixels taller than the window and the reader got a third
 * scrollbar under two panes that already scroll.
 *
 * The panes reach for the window's bottom edge instead, measured from the point in the
 * document where they start. Because the page's own height is that start plus the panes,
 * the page ends exactly at the window's bottom whatever the head costs — and it stays that
 * height while the reader scrolls, which a measurement taken from the window's top would
 * not.
 */

/** The width at which two panes stand beside each other instead of stacked. */
export const PANES_MEDIA = '(min-width: 64rem)'

/** The space under the panes, so the last line is not flush with the screen's edge. */
export const PANE_FOOT = 16

/** Below this a pane is a letterbox, and a letterbox reads worse than a scrolling page. */
export const PANE_MIN = 320

/** The height of one pane, given where the split starts in the document. */
export function paneHeight(topInDocument: number, viewport: number): number {
  if (!Number.isFinite(topInDocument) || !Number.isFinite(viewport)) return PANE_MIN
  return Math.max(PANE_MIN, Math.round(viewport - PANE_FOOT - topInDocument))
}
