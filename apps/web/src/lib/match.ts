/**
 * When two spellings of a word are the same word.
 *
 * One rule, in two languages. `packages/core/src/ocrrag_core/snippet.py` decides whether a
 * retrieved passage shares a word with the query — that decision sorts a row under «Найдено»
 * or under «ближайшее по смыслу», and it decides where the server cuts the window. This
 * file decides which letters the row marks. When the two disagreed, a row the server called
 * an exact match could show no mark at all: «арендная плата» matched «Аренда помещения» by
 * the server's first-four-letters rule and marked nothing by the screen's `slice(0, -1)`
 * rule. A search row that claims a match it does not show is worse than one that shows none
 * — it teaches the reader the highlighter is broken.
 *
 * So the rule lives here once, and `snippet.py` restates it character for character. The
 * two tests that hold the pair together are `match.test.ts` and
 * `packages/core/tests/test_snippet.py`; both list the same table of pairs.
 */

/**
 * `ё` as `е`, both cases.
 *
 * A document typed with the wrong key is the same document. Search that answers «ничего не
 * нашлось» about a page the reader is looking at is the worst answer it can give, and the
 * pair `ещё`/`Еще` is common enough to meet on the first page of any Russian corpus.
 */
export function foldYo(text: string): string {
  return text.toLocaleLowerCase('ru-RU').replace(/ё/g, 'е')
}

/** How many letters two spellings of a word must share to be the same word. */
export const STEM = 4

const MIN_STEM_WORD = 5

/**
 * The part of a word another spelling of it must share: `аренда` and `арендная` → `арен`.
 *
 * Russian inflects the end of a word and leaves the beginning alone, so one letter is
 * dropped from the end and four are taken from the start. Taking four *as typed* was the
 * earlier mistake: `арендная` kept `арен` while `аренда` kept `аренд`, and a word did not
 * match its own adjective. A word shorter than five letters is its own stem (`срок`, `ндс`),
 * because there is no letter to drop and still have a word.
 */
export function wordStem(word: string): string {
  let folded = foldYo(word)
  if (folded.length < MIN_STEM_WORD) return folded
  // One letter off the end, four from the start: the part any spelling of the word keeps.
  if (folded.length > STEM) folded = folded.slice(0, -1)
  return folded.slice(0, STEM)
}

/** `ё` folded to `е` without moving a single character: a match maps back to its text. */
const YO_TO_E: Record<string, string> = { ё: 'е', Ё: 'Е' }

export function foldYoInPlace(text: string): string {
  return text.replace(/[ёЁ]/g, (letter) => YO_TO_E[letter] ?? letter)
}
