import { describe, expect, it } from 'vitest'

import { DOUBT_REASONS } from './wire'

import { DOUBT_NOTE, DOUBT_ORDER, DOUBT_WORD, doubtWord, doubtWords, type Doubt } from './review'

/**
 * The rule lives on the server (`ocrrag_core.review`, tested there against the chunker).
 * What is tested here is the language: one word per reason, one sentence per reason, and an
 * order that says which reason is worse.
 *
 * The *set* of reasons is not tested here — it is generated from `lib-layout` into
 * `lib/wire.ts`, and a copy in a test would be one more thing to keep in step
 * (ADR-0077). What is tested is that this build has language for every reason it may see.
 */
describe('review words', () => {
  it('has a word and a sentence for every reason the server can send', () => {
    expect(DOUBT_ORDER).toEqual([...DOUBT_REASONS])
    for (const reason of DOUBT_REASONS) {
      expect(DOUBT_WORD[reason]).toBeTruthy()
      expect(DOUBT_NOTE[reason]).toBeTruthy()
    }
  })

  it('joins the reasons it was given, worst first and each once', () => {
    expect(doubtWords(['boxes', 'order'])).toBe('порядок · рамки')
    expect(doubtWords(['text', 'text'])).toBe('текст')
  })

  it('keeps a reason this build has no word for instead of dropping it', () => {
    // A server that grows a fifth reason must not make a flagged page read as a clean one.
    const unseen = 'tables' as Doubt
    expect(doubtWords(['boxes', unseen])).toBe('рамки · tables')
    expect(doubtWord(unseen)).toBe('tables')
  })

  it('says nothing when there is nothing to say', () => {
    expect(doubtWords([])).toBe('')
  })
})
