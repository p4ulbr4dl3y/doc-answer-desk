/**
 * How a cell is drawn: its alignment, its wrapping, and which cell a search sent you to.
 *
 * These rules were three private functions at the top of `DocumentTable`, and they are the
 * part of the table that has nothing to do with the table's state: a number lines up, a
 * column holds its line or wraps it, a total stands apart from what it adds up, and the
 * first row with a hit is the row a search lands in. Kept here, they are testable without
 * rendering a table and without a box.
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
 * How a cell holds its line.
 *
 * A table on a phone has one honest choice: keep the columns whole and let the box scroll,
 * or squeeze them until words are cut in half. Six columns in 322px is never readable, so
 * short cells hold their line, the table takes the width it needs, and `.scroll-x` says
 * there is more. Long cells wrap at word boundaries without syllable hyphenation so headers
 * and descriptions never collapse into `Но- / мен- / кла- / тура` inside a tight column.
 *
 * A column that hugs its content (`hug` from `table-fit.ts`) goes one step further and holds
 * *every* cell on one line: the browser then measures the column, and "№" stops taking a
 * fifth of the table. The two answers are one class string on purpose - `whitespace-nowrap`
 * and `whitespace-pre-line` are the same utility, and a cell that carried both would be drawn
 * by whichever came later in the stylesheet, a coin toss nobody can read in the markup.
 */
export function cellText(text: string, hug: boolean): string {
  if (hug) return 'whitespace-nowrap'
  const wraps = 'whitespace-pre-line break-words'
  // Only a narrow screen needs the trade: a phone cannot fit six columns, and a label cut
  // in half reads worse than a scroll. On a sheet there is room, and wrapping is right.
  return text.trim().length <= SHORT_CELL ? `${wraps} max-md:whitespace-pre` : wraps
}

/**
 * A heading is read in the same voice as the column under it.
 *
 * The heading used to be `.rule-label` - 12px, uppercase, a tracking stretch and the faintest
 * ink in the palette - while the numbers under it were 14px of full ink. The one line that
 * says what the table *is* was the hardest line in it to read, and on a table of five columns
 * it is read five times. A heading is the label of a column, not a kicker over a section: it
 * keeps the interface face, the table's own size, and the softer ink.
 *
 * Its edge comes from the column, not from the words of the heading: "Стоимость 1 кг" is not
 * a number, it is the name of a column of numbers (`columnAligns`).
 */
export function headerClass(right = false, compact = false): string {
  const base = compact
    ? // A fragment's step is 6 px on the right, like its cells (ADR-0118): a heading that
      // keeps the page's 12 px each side pushes the table past the box it has to fit in.
      'border-b border-rule py-1 pr-1.5 align-bottom font-sans font-medium text-ink-soft'
    : 'border-b border-rule px-3 py-2 align-bottom font-sans font-medium text-ink-soft'
  return right ? `${base} text-right tabular-nums` : base
}

/**
 * A row whose label is the word itself: "Итого:", "Всего", "Итого по разделу 3".
 *
 * The rule is "this cell is a label, not a sentence": the word stands alone, or leads a
 * "по разделу" of its own. "Итого не совпало" begins with the word and is a remark, and a
 * remark styled as a total is worse than a total unstyled - it tells the reader the table
 * adds up where it does not.
 */
const TOTAL = /^(?:итого|всего|итог|total)(?:\s+по\s+\S.*)?\s*:?$/iu

/** A row that adds the table up, where a document prints one. */
export function isTotalRow(cells: readonly { text: string }[]): boolean {
  return cells.some((cell) => TOTAL.test(cell.text.trim()))
}

/**
 * The class of a cell in a total row: separated from what it sums, and still aligned by value.
 *
 * The word "Итого" is not moved to the head of the row. A viewer does not carry a document's
 * words across its columns: if the label stands over the column it does not belong to, that
 * is a matter for a correction, and a correction has its own screen (ADR-0106). What the row
 * says here is that the table ends and adds up.
 */
export function totalClass(base: string, text: string, numeric?: boolean): string {
  return `${numericClass(base, text, numeric)} border-t-2 border-rule font-medium`
}

/** The caption a table is announced by: its columns, or an honest "no headings". */
export function captionOf(
  header: { cells: readonly { text: string }[] } | undefined,
  body: readonly { cells: readonly { text: string }[] }[],
): string {
  const labels = (header?.cells ?? body[0]?.cells ?? [])
    .map((cell) => cell.text.trim())
    .filter(Boolean)
  return labels.length > 0 ? labels.join(', ') : 'без заголовков'
}

/** The separator between parts of the note: the same one the fragment text uses. */
const NOTE_DIVIDER = ' · '

/**
 * What to print under a table window so it does not pass itself off as the whole table.
 *
 * `index` is the number of the window's first row in the table (0 — the window starts at the
 * beginning), `total` is how many rows the table has, `headed` — whether the table printed a
 * heading. An empty string means there is nothing to say: a window from the start, with its
 * heading, is not a fragment, and a note under it would be noise.
 *
 * "Без заголовков" is printed for a sighted reader, not only in `aria-label`: four unnamed
 * values with no explanation read as a breakage rather than as a table without a heading.
 */
export function fragmentNote({
  index,
  total,
  headed,
}: {
  index: number
  total?: number
  headed: boolean
}): string {
  const parts: string[] = []
  if (index > 0) {
    // `index` counts from zero, a reader counts from one. Without `total` the number is still
    // worth printing: it says there was something above.
    parts.push(total && total > 0 ? `строка ${index + 1} из ${total}` : `строка ${index + 1}`)
  }
  if (!headed) parts.push('без заголовков')
  return parts.join(NOTE_DIVIDER)
}

/** Right-aligned and tabular for a value, plain for prose. */
export function numericClass(base: string, text: string, numeric?: boolean): string {
  if (!(numeric ?? isNumericCell(text))) return base
  return `${base} text-right tabular-nums${FIXED_DECIMALS.test(text.trim()) ? ' whitespace-nowrap' : ''}`
}
