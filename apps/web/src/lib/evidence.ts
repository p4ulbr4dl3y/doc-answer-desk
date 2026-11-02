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

/** Past this share of a fragment, a highlight stops pointing and starts painting. */
const TRIVIAL_SHARE = 0.5

const MIN_TOKEN = 3

const WORD = /[\p{L}\p{N}]/u

/**
 * Russian inflects the end of a word, so a claim and a page meet at the stem: "законы" has
 * to find "законом", or the panel reports no overlap between two texts that say the same
 * thing. The stem is the word with its ending cut, not a dictionary lemma.
 */
function stem(token: string): string {
  if (token.length >= 7) return token.slice(0, -2)
  if (token.length >= 5) return token.slice(0, -1)
  return token
}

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

/** The fragment split into what the claim borrowed and what it did not. */
function markStems(text: string, stems: readonly string[]): Segment[] {
  if (stems.length === 0 || text.length === 0) return text ? [{ text, hit: false }] : []
  const pattern = new RegExp(`(?<![\\p{L}\\p{N}])(${stems.map(escapePattern).join('|')})`, 'giu')
  const segments: Segment[] = []
  let last = 0
  for (const match of text.matchAll(pattern)) {
    const [from, to] = wholeWord(text, match.index, match.index + match[0].length)
    if (from < last) continue
    if (from > last) segments.push({ text: text.slice(last, from), hit: false })
    segments.push({ text: text.slice(from, to), hit: true })
    last = to
  }
  if (last < text.length) segments.push({ text: text.slice(last), hit: false })
  return segments
}

export type Overlap = {
  /** The claim's words that the fragment really contains. */
  tokens: string[]
  segments: Segment[]
  /** The two texts share no word: nothing to mark, and silence would look like a bug. */
  empty: boolean
  /** Too much is shared: the claim is the fragment, and sweeping it says nothing. */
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
  const shared = stems.filter((value) =>
    new RegExp(`(?<![\\p{L}\\p{N}])${escapePattern(value)}`, 'iu').test(fragment),
  )
  const segments = markStems(fragment, shared)
  const marked = segments.reduce(
    (total, segment) => total + (segment.hit ? segment.text.length : 0),
    0,
  )
  return {
    tokens: shared,
    segments,
    empty: shared.length === 0,
    trivial: fragment.length > 0 && marked / fragment.length > TRIVIAL_SHARE,
  }
}
