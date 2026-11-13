import type { Doubt } from '@/api/types'
import { DOUBT_REASONS } from './wire'

export type { Doubt }

/**
 * The words of the doubt report, and nothing else.
 *
 * The rule itself is `ocrrag_core.review` and runs on the server: it mirrors the chunker, so
 * a page the list flags is a page the chunker will actually misread. Keeping a second copy
 * of the geometry in the browser would let the two disagree — and the one in the browser
 * would be the one that is wrong, silently, on the screen that exists to catch mistakes.
 *
 * What stays here is language: a report is read as words, and a word is not a rule.
 */

/**
 * Worst first: a page with nothing on it is a bigger problem than a missing box.
 *
 * The order is the server's (`DOUBT_ORDER` in `lib-layout`), generated into
 * `lib/wire.ts`: the queue sorts by it, so a second copy here would be a second
 * opinion about which page a reader sees first (ADR-0077).
 */
export const DOUBT_ORDER: readonly Doubt[] = DOUBT_REASONS

/** The word for one reason. A reason this build has no word for is not printed as a gap. */
export const DOUBT_WORD: Record<Doubt, string> = {
  empty: 'пусто',
  order: 'порядок',
  text: 'текст',
  boxes: 'рамки',
}

/**
 * One sentence per reason, said once. A page carries the word; the list carries the meaning,
 * so a reader who lands on page 40 does not have to guess what «порядок» pointed at.
 */
export const DOUBT_NOTE: Record<Doubt, string> = {
  empty: 'ничего не распознано',
  order: 'разрез не нашёлся, строки могут читаться поперёк колонок',
  text: 'шапка или колонтитул несёт смысл и будет выброшен',
  boxes: 'у блока нет координат, страницу нечем разметить',
}

/** The word for one reason, or the token itself when this build has no word for it yet. */
export function doubtWord(reason: Doubt): string {
  return DOUBT_WORD[reason] ?? reason
}

/**
 * The reasons in the order the report uses, as one quiet line: «порядок · текст».
 *
 * A reason the order does not name is kept at the end as its own token rather than dropped:
 * silently losing a reason would tell a reader a page is fine when the server flagged it.
 */
export function doubtWords(reasons: readonly Doubt[]): string {
  const known = DOUBT_ORDER.filter((reason) => reasons.includes(reason))
  const rest = reasons.filter((reason) => !DOUBT_ORDER.includes(reason))
  return [...known, ...rest].map(doubtWord).join(' · ')
}

/**
 * The next page the report still asks a person for, or `null` when it asks for none.
 *
 * The rule stays the server's (ADR-0044): a page is doubtful when the report gave it
 * reasons, and the server empties them once a person's revision exists. This only chooses
 * among the rows that arrived — the first one after the page on screen, wrapping to the
 * beginning, so twenty doubtful pages are twenty steps forward and not twenty searches
 * through a list (ADR-0109).
 */
export function nextDoubtful(
  pages: readonly { index: number; reasons: readonly Doubt[] }[],
  after?: number,
): number | null {
  const owed = pages.filter((page) => page.reasons.length > 0).map((page) => page.index)
  if (owed.length === 0) return null
  const sorted = [...owed].sort((a, b) => a - b)
  if (after === undefined) return sorted[0] ?? null
  return sorted.find((index) => index > after) ?? sorted[0] ?? null
}
