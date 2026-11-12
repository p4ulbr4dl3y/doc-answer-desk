import { describe, expect, it } from 'vitest'

import { highlight, queryTokens } from './document'
import { foldYo, wordStem } from './match'

const marked = (text: string, query: string) =>
  highlight(text, query)
    .filter((segment) => segment.hit)
    .map((segment) => segment.text)

/**
 * The table both sides of the wire must agree on.
 *
 * `packages/core/tests/test_snippet.py` lists the same pairs against the server's
 * `word_stem`. A pair that marks nothing here while the server calls it a match is a row
 * that claims a match it cannot show; a pair the screen marks while the server called it a
 * near-miss is a row filed under «слова запроса здесь нет» with the words lit up.
 */
const SAME_WORD: [string, string][] = [
  // A word and its own adjective: the stem is taken after the inflection, so both end up
  // at «арен». The old rule kept «аренд» and «арен», and the row went unmarked.
  ['Аренда помещения', 'арендная плата'],
  ['Оплачивать ежемесячно', 'оплата'],
  ['Поставками занимается отдел', 'поставка'],
  ['Срок оплаты — 11 месяцев', 'сроки'],
  // `ё` and `е` are one letter: a document typed on the wrong key is the same document.
  ['Еще один пункт', 'ещё'],
  ['Всё имущество', 'все'],
]

const DIFFERENT_WORDS: [string, string][] = [
  ['Конденсат в отчёте', 'ндс'],
  ['Наклонная поверхность', 'клон'],
]

describe('foldYo', () => {
  it('folds both cases of ё onto е', () => {
    expect(foldYo('Ещё ВСЁ Ёлка')).toBe('еще все елка')
  })
})

describe('wordStem', () => {
  it('cuts the inflection before it cuts to four letters', () => {
    expect(wordStem('арендная')).toBe('арен')
    expect(wordStem('аренда')).toBe('арен')
    expect(wordStem('Поставками')).toBe('пост')
    expect(wordStem('оплата')).toBe('опла')
  })

  it('keeps a short word whole, because there is no inflection to remove', () => {
    expect(wordStem('срок')).toBe('срок')
    expect(wordStem('ндс')).toBe('ндс')
  })
})

describe('the screen marks what the server calls a match', () => {
  for (const [text, query] of SAME_WORD) {
    it(`${query} in «${text}»`, () => {
      expect(wordStem(queryTokens(query)[0] ?? '')).not.toBe('')
      expect(marked(text, query).length).toBeGreaterThan(0)
    })
  }

  for (const [text, query] of DIFFERENT_WORDS) {
    it(`${query} is not in «${text}»`, () => {
      expect(marked(text, query)).toEqual([])
    })
  }
})

describe('a query of one letter', () => {
  it('marks nothing rather than half the page', () => {
    expect(queryTokens('я')).toEqual([])
    expect(marked('Я и ты', 'я')).toEqual([])
  })
})
