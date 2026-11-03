import { describe, expect, it } from 'vitest'

import { DOUBT_NOTE, DOUBT_ORDER, DOUBT_WORD, doubtWords } from './review'

/**
 * The rule lives on the server (`ocrrag_core.review`, tested there against the chunker).
 * What is tested here is the language: one word per reason, one sentence per reason, and an
 * order that says which reason is worse.
 */
describe('review words', () => {
  it('has a word and a sentence for every reason, in the same order', () => {
    expect(DOUBT_ORDER).toEqual(['empty', 'order', 'text', 'boxes'])
    for (const reason of DOUBT_ORDER) {
      expect(DOUBT_WORD[reason]).toBeTruthy()
      expect(DOUBT_NOTE[reason]).toBeTruthy()
    }
  })

  it('joins the reasons it was given, worst first and each once', () => {
    expect(doubtWords(['boxes', 'order'])).toBe('порядок · рамки')
    expect(doubtWords(['text', 'text'])).toBe('текст')
  })

  it('says nothing when there is nothing to say', () => {
    expect(doubtWords([])).toBe('')
  })
})
