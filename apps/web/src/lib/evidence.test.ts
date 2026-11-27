import { describe, expect, it } from 'vitest'

import { evidenceOverlap } from './evidence'

const PAGE =
  'Общественные объединения равны перед законом. Никто не может быть принуждён к вступлению в какое-либо объединение.'

describe('evidenceOverlap', () => {
  it('finds the words the answer took from the page', () => {
    const overlap = evidenceOverlap('Вступление в объединение не может быть принудительным', PAGE)
    // The stems are four letters of the word minus its inflection (`объединение` → `объе`);
    // what matters here is that the quotation's own words are among them.
    expect(overlap.tokens.length).toBeGreaterThan(0)
    expect(overlap.tokens.every((token) => token.length >= 3)).toBe(true)
    expect(overlap.segments.some((segment) => segment.hit && segment.text.length > 3)).toBe(true)
    expect(overlap.segments.some((segment) => segment.hit)).toBe(true)
    expect(overlap.empty).toBe(false)
    expect(overlap.trivial).toBe(false)
  })

  it('matches an inflected form through the stem, not the word as typed', () => {
    const overlap = evidenceOverlap('законы', PAGE)
    expect(overlap.empty).toBe(false)
  })

  it('says nothing is shared when nothing is', () => {
    const overlap = evidenceOverlap('Государство обязано платить налоги немедленно', PAGE)
    expect(overlap).toMatchObject({ empty: true, trivial: false, tokens: [] })
  })

  it('refuses to sweep a fragment the claim already is', () => {
    expect(evidenceOverlap(PAGE, PAGE).trivial).toBe(true)
  })

  it('still marks a claim the answerer quoted with one clause of context', () => {
    // The ordinary case: the claim is the page's own sentence, and the fragment carries the
    // rest of the clause. This used to arrive with no mark at all, which is why a dock with a
    // real claim showed none.
    const claim = 'Арендная плата вносится не позднее 5-го числа каждого месяца'
    const fragment =
      'Арендная плата вносится не позднее 5-го числа каждого месяца, следующего за расчётным, на расчётный счёт Арендодателя.'
    const overlap = evidenceOverlap(claim, fragment)
    expect(overlap.trivial).toBe(false)
    expect(overlap.segments.some((segment) => segment.hit)).toBe(true)
  })

  it('ignores the words a sentence is held together with', () => {
    const overlap = evidenceOverlap('который также является поэтому', PAGE)
    expect(overlap.empty).toBe(true)
  })

  it('has nothing to mark in an empty fragment and does not divide by zero', () => {
    expect(evidenceOverlap('объединение', '')).toMatchObject({ empty: true, trivial: false })
  })
})
