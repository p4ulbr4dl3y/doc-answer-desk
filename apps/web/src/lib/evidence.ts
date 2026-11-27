import type { TextSpan } from '@/api/types'
import { stem } from './document'
import { foldYoInPlace } from './match'
import type { Segment } from './document'

/**
 * Words that hold a sentence together without claiming anything. A claim and a page always
 * share "который", "также" and "является"; marking them would sweep the fragment and call
 * the sweep evidence.
 */
const FUNCTION_WORDS = new Set([
  'без',
  'буд',
  'был',
  'быт',
  'весь',
  'все',
  'всё',
  'вся',
  'где',
  'для',
  'если',
  'ест',
  'есть',
  'ещё',
  'еще',
  'имен',
  'как',
  'котор',
  'между',
  'може',
  'можн',
  'надо',
  'над',
  'нужн',
  'под',
  'посл',
  'потом',
  'при',
  'про',
  'свой',
  'себя',
  'так',
  'такж',
  'там',
  'тогда',
  'того',
  'тоже',
  'толь',
  'тут',
  'уже',
  'чем',
  'чере',
  'что',
  'чтоб',
  'эта',
  'эти',
  'это',
  'этот',
])

/**
 * At this share of a fragment, a highlight stops pointing and starts painting.
 *
 * A claim is usually the page's own sentence, so overlap is the evidence working, not a
 * highlighter gone haywire. What makes a sweep useless is the fragment having nothing *else*
 * to say — almost every character of it is a word the claim used. Counted in characters, not
 * in words: a claim that quotes a long clause accounts for most of the fragment's words
 * while passing over its shorter ones, and a word count that lets "могут", "быть" and
 * "какое-либо" clear the bar is measuring the plumbing of the sentence, not its terms.
 */
const TRIVIAL_SHARE = 0.9

const MIN_TOKEN = 3

const WORD = /[\p{L}\p{N}]/u

/** The characters that carry meaning; a space is the same space whatever it separates. */
const CONTENT = /[\p{L}\p{N}]/gu

/**
 * The claim's own words, as stems. Unlike the search highlighter this keeps them apart: the
 * stems are matched one by one against the fragment, so nothing is stemmed twice and a
 * found word is never shortened out of its own match.
 */
function claimStems(claim: string): string[] {
  const words = claim.toLocaleLowerCase('ru-RU').split(/[^\p{L}\p{N}]+/u)
  const stems = new Set(
    words
      .filter((word) => word.length >= MIN_TOKEN)
      .map(stem)
      .filter((value) => value.length >= MIN_TOKEN && !FUNCTION_WORDS.has(value)),
  )
  return [...stems].sort((left, right) => right.length - left.length)
}

function escapePattern(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/** A stem matches inside a word, so the mark grows back to the whole word it found. */
function wholeWord(text: string, start: number, end: number): [number, number] {
  let from = start
  let to = end
  while (from > 0 && WORD.test(text[from - 1] ?? '')) from -= 1
  while (to < text.length && WORD.test(text[to] ?? '')) to += 1
  return [from, to]
}

/** Split `text` using exact character offsets supplied by the server. */
export function segmentsFromSpans(text: string, spans: readonly TextSpan[]): Segment[] {
  if (spans.length === 0 || text.length === 0) return text ? [{ text, hit: false }] : []
  const segments: Segment[] = []
  let last = 0
  for (const span of spans) {
    const from = Math.max(last, Math.min(text.length, span.start))
    const to = Math.max(from, Math.min(text.length, span.end))
    if (from > last) segments.push({ text: text.slice(last, from), hit: false })
    if (to > from) segments.push({ text: text.slice(from, to), hit: true })
    last = to
  }
  if (last < text.length) segments.push({ text: text.slice(last), hit: false })
  return segments
}

/** Mark server-provided stems/terms in `text` using folded ё/е matching and whole-word expansion. */
export function markTerms(text: string, terms: readonly string[]): Segment[] {
  if (terms.length === 0 || text.length === 0) return text ? [{ text, hit: false }] : []
  const sorted = [...new Set(terms.filter(Boolean))].sort((a, b) => b.length - a.length)
  if (sorted.length === 0) return [{ text, hit: false }]
  const folded = foldYoInPlace(text)
  const pattern = new RegExp(`(?<![\\p{L}\\p{N}])(${sorted.map(escapePattern).join('|')})`, 'giu')
  const segments: Segment[] = []
  let last = 0
  for (const match of folded.matchAll(pattern)) {
    const [from, to] = wholeWord(text, match.index, match.index + match[0].length)
    if (from < last) continue
    if (from > last) segments.push({ text: text.slice(last, from), hit: false })
    segments.push({ text: text.slice(from, to), hit: true })
    last = to
  }
  if (last < text.length) segments.push({ text: text.slice(last), hit: false })
  return segments
}

/** The fragment split into what the claim borrowed and what it did not. */
function markStems(text: string, stems: readonly string[]): Segment[] {
  return markTerms(text, stems)
}

export type Overlap = {
  /** The claim's words that the fragment really contains. */
  tokens: string[]
  segments: Segment[]
  /** The two texts share no word: nothing to mark, and silence would look like a bug. */
  empty: boolean
  /** Almost all of it is shared: the claim is the fragment, and sweeping it says nothing. */
  trivial: boolean
}

/**
 * What the answer took from the page.
 *
 * Marking the question was marking the wrong text: a reader asks "о чём конституция" and
 * the passage answers with "идеологическое многообразие", so the panel highlighted nothing
 * and looked broken. The claim and the fragment are the two texts a reader is comparing,
 * and the words they share are the evidence the answer actually leaned on.
 */
export function evidenceOverlap(claim: string, fragment: string): Overlap {
  const stems = claimStems(claim)
  // The fragment is folded (`ё` → `е`) length for length, the way the search highlighter
  // folds it: a stem is written in the claim's spelling, so «Еще» and «ещё» were one word
  // that never met its own quotation.
  const folded = foldYoInPlace(fragment)
  const shared = stems.filter((value) =>
    new RegExp(`(?<![\\p{L}\\p{N}])${escapePattern(value)}`, 'iu').test(folded),
  )
  const segments = markStems(fragment, shared)
  // Counted in letters, not in characters: spaces and punctuation are the same text whichever
  // words they separate, and counting them let a wash of an identical quote sit at 0.77.
  const content = (text: string) => (text.match(CONTENT) ?? []).length
  const total = content(fragment)
  const marked = segments.reduce(
    (sum, segment) => sum + (segment.hit ? content(segment.text) : 0),
    0,
  )
  return {
    tokens: shared,
    segments,
    empty: shared.length === 0,
    trivial: total > 0 && marked / total >= TRIVIAL_SHARE,
  }
}
