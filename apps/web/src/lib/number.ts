/**
 * Is this cell a number, and if so which number.
 *
 * A document writes numbers the way its country writes them: "120 000 руб.", "45 700,50 ₽",
 * "(12 000)" for a loss, "+7 000", "12,5%", "—" where a number would have been. A screen
 * needs one answer - align it to the right - and a spreadsheet needs another: the value
 * itself, so the column can be summed instead of looked at.
 *
 * Both answers come from here, because a table whose column is right-aligned by one rule and
 * imported by another is a table that disagrees with itself between the page and Excel.
 */

/** Characters that are part of a number's marks, not of its value. */
const MARKS = /[\s.,%+−\-()\u00a0\u202f]/gu

/** A unit written after the value: "руб.", "тыс.", "₽", "$", "млн", "млрд". */
const SCALE = /(?:₽|руб|р\.|rub|usd|eur|\$|€|тыс|млн|млрд|трлн)(?:\s|\.|$)/giu

/** A dash or a word that stands where a number would stand. */
const EMPTY_VALUE = /^(?:[—–-]|н\/?д|нет)$/iu

/** Multipliers of the scale a value is written in. */
const MULTIPLIERS: readonly [RegExp, number][] = [
  [/млрд|трлн/iu, 1e9],
  [/млн/iu, 1e6],
  [/тыс/iu, 1e3],
]

export type NumberReading = { kind: 'value'; value: number } | { kind: 'empty' } | { kind: 'text' }

/**
 * What a cell says, as a number.
 *
 * `empty` is not `text`: "—" and "н/д" sit in a column of numbers and mean "there was no
 * number", and a spreadsheet that writes them as text breaks the column it fills.
 */
export function readNumber(text: string): NumberReading {
  const value = text.trim()
  if (!value) return { kind: 'text' }
  if (EMPTY_VALUE.test(value)) return { kind: 'empty' }
  let scale = 1
  let body = value
  for (const [pattern, factor] of MULTIPLIERS) {
    if (pattern.test(body)) {
      scale = factor
      body = body.replace(pattern, ' ')
      break
    }
  }
  // A unit is not a word: "руб." and "₽" are what the number was counted in, and they leave
  // before the check "is anything that is not a number left" runs.
  body = body.replace(SCALE, ' ')
  const negative = /^\(.*\)$/u.test(body) || /^[−-]/u.test(body.trim())
  const bare = body.replace(MARKS, '')
  // What survives the marks of a number must be its digits. "5 млн упаковок" leaves
  // "упаковок" - a sentence about a quantity, not a quantity.
  if (!/^\d+$/u.test(bare)) return { kind: 'text' }
  const numeric = Number.parseFloat(
    body
      .replace(SCALE, ' ')
      .replace(/[\s\u00a0\u202f]/gu, '')
      .replace(/%$/u, '')
      .replace(/[()]/g, '')
      .replace(',', '.')
      .replace(/[−+]/gu, ' '),
  )
  if (!Number.isFinite(numeric)) return { kind: 'text' }
  return { kind: 'value', value: (negative ? -Math.abs(numeric) : numeric) * scale }
}

/** Whether a cell is a number, a dash standing for one, or neither. */
export function isNumericCell(text: string): boolean {
  return readNumber(text).kind !== 'text'
}

/** The digits of a value as it was written, without its unit: "120 000 руб." -> 120000. */
export function digitsOf(text: string): number | null {
  const reading = readNumber(text)
  return reading.kind === 'value' ? reading.value : null
}

/** A value with the decimals it was written with, so a spreadsheet keeps the kopecks. */
export function decimalsOf(text: string): number {
  const match = text.match(/[.,](\d{1,4})(?:[^\d]|$)/u)
  return match?.[1]?.length ?? 0
}

/** A value with a percentage sign, which a spreadsheet should show as a percentage. */
export function isPercent(text: string): boolean {
  return /%\s*$/u.test(text.trim())
}

/**
 * A number as a spreadsheet stores a percentage: `12,5%` is the value 0,125 with a percent
 * format. A cell given 12.5 there reads as "1250%" - the sign is a format, not a unit.
 */
export function fractionOf(text: string): number | null {
  const value = digitsOf(text)
  return value === null ? null : value / 100
}
