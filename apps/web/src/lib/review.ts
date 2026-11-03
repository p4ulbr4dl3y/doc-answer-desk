import type { Doubt } from '@/api/types'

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

/** Worst first: a page with nothing on it is a bigger problem than a missing box. */
export const DOUBT_ORDER: readonly Doubt[] = ['empty', 'order', 'text', 'boxes']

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

/** The reasons in the order the report uses, as one quiet line: «порядок · текст». */
export function doubtWords(reasons: readonly Doubt[]): string {
  return DOUBT_ORDER.filter((reason) => reasons.includes(reason))
    .map((reason) => DOUBT_WORD[reason])
    .join(' · ')
}
