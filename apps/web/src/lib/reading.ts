/**
 * How a page got its text, in a reader's words (ADR-0094).
 *
 * The server says which path read the page — the file's own text layer, the quick reading
 * or the thorough one — and, when the quick reading was not enough, the engine's codes for
 * why. Nothing here names an engine: a reader chooses between «быстро» and «точно», not
 * between products, and the pipeline behind those words can change without this file.
 */
import type { PageReading } from '@/api/types'

type Route = PageReading['route']

const WORDS: Record<Route, string> = {
  digital: 'текст из файла',
  fast: 'быстрое чтение',
  vlm: 'точное чтение',
}

/** Why the quick reading was not kept. A code this table does not know is not shown. */
const WHY: Record<string, string> = {
  complex_layout: 'на странице таблица или колонки',
  low_confidence: 'быстрое чтение было неуверенным',
  low_confidence_tail: 'быстрое чтение было неуверенным',
  low_numeric_confidence: 'быстрое чтение сомневалось в числах',
  numeric_conflict: 'быстрое чтение сомневалось в числах',
  empty_ocr: 'быстрое чтение ничего не нашло',
  short_ocr: 'быстрое чтение почти ничего не нашло',
  garbled_unicode: 'быстрое чтение дало нечитаемые символы',
  primary_engine_error: 'быстрое чтение не сработало',
}

/** The two or three words that stand next to a page number. */
export function readingWords(reading: PageReading): string {
  return WORDS[reading.route]
}

/** The sentence behind those words: what happened to the page, and why when it is known. */
export function readingNote(reading: PageReading): string {
  if (reading.route === 'digital')
    return 'В файле уже был текст: страницу не пришлось распознавать.'
  if (reading.route === 'fast') return 'Страница распознана быстро: сомнений не возникло.'
  if (reading.reasons.includes('requested')) return 'Страница прочитана точной моделью по запросу.'
  const why = [...new Set(reading.reasons.map((code) => WHY[code]).filter(Boolean))]
  return why.length > 0
    ? `Страница прочитана точной моделью: ${why.join(', ')}.`
    : 'Страница прочитана точной моделью.'
}

const ORDER: readonly Route[] = ['digital', 'fast', 'vlm']
const COUNTED: Record<Route, string> = { digital: 'из файла', fast: 'быстро', vlm: 'точно' }

/**
 * A whole document in one line: «из файла 6 · быстро 150 · точно 12».
 *
 * A one-page document gets the words of its page. Empty when the engine reported nothing,
 * which is every pipeline that reads one way only: there is no choice to describe.
 */
export function readingSummary(readings: readonly PageReading[]): string {
  return readingCountsLabel({
    digital: readings.filter((reading) => reading.route === 'digital').length,
    fast: readings.filter((reading) => reading.route === 'fast').length,
    vlm: readings.filter((reading) => reading.route === 'vlm').length,
  })
}

/** The same line from the three numbers a job report carries, which has no pages to list. */
export function readingCountsLabel(counts: Partial<Record<Route, number>> | null | undefined) {
  const found = ORDER.map((route) => ({ route, count: counts?.[route] ?? 0 })).filter(
    ({ count }) => count > 0,
  )
  const [only] = found
  if (!only) return ''
  if (found.length === 1 && only.count === 1) return WORDS[only.route]
  return found.map(({ route, count }) => `${COUNTED[route]} ${count}`).join(' · ')
}

/** What the page re-read is called: it is the thorough reading wherever there is one. */
export function rereadPageLabel(thorough: boolean): string {
  return thorough ? 'Прочитать точно' : 'Распознать заново'
}

/** The same act, explained on hover. */
export function rereadPageTitle(thorough: boolean): string {
  return thorough
    ? 'Прочитать эту страницу заново точной моделью: дольше, но надёжнее'
    : 'Распознать эту страницу заново с помощью OCR'
}
