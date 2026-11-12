/**
 * How a cell is drawn: its alignment, its wrapping, and which cell a search sent you to.
 *
 * These rules were three private functions at the top of `DocumentTable`, and they are the
 * part of the table that has nothing to do with the table's state: a number lines up, a
 * short cell holds its line on a phone, and the first row with a hit is the row a search
 * lands in. Kept here, they are testable without rendering a table and without a box.
 */

import { isNumericCell } from './page-table'

/** A cell short enough to be a label or a number, and not prose. */
const SHORT_CELL = 24

/**
 * A money value with a fixed number of decimals: the only cells that read as a column
 * without alignment, because their decimal separators line up by themselves.
 */
const FIXED_DECIMALS = /[.,]\d{2}(?:[^\d]|$)/

/**
 * A table on a phone has one honest choice: keep the columns whole and let the box scroll,
 * or squeeze them until words are cut in half. Six columns in 322px is never readable, so
 * short cells hold their line, the table takes the width it needs, and `.scroll-x` says
 * there is more. Long cells are prose and still wrap — hyphenated, not chopped.
 */
export function cellText(text: string): string {
  const wraps = 'whitespace-pre-line break-words hyphens-auto'
  // Only a narrow screen needs the trade: a phone cannot fit six columns, and a label cut
  // in half reads worse than a scroll. On a sheet there is room, and wrapping is right.
  return text.trim().length <= SHORT_CELL ? `${wraps} max-md:whitespace-pre` : wraps
}

/** Right-aligned and tabular for a value, plain for prose. */
export function numericClass(base: string, text: string): string {
  if (!isNumericCell(text)) return base
  return `${base} text-right tabular-nums${FIXED_DECIMALS.test(text.trim()) ? ' whitespace-nowrap' : ''}`
}
