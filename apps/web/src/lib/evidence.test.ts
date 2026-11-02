import { describe, expect, it } from 'vitest'

import { evidenceOverlap } from './evidence'

const PAGE =
  'Общественные объединения равны перед законом. Никто не может быть принуждён к вступлению в какое-либо объединение.'

describe('evidenceOverlap', () => {
  it('finds the words the answer took from the page', () => {
    const overlap = evidenceOverlap('Вступление в объединение не может быть принудительным', PAGE)
    expect(overlap.tokens).toContainEqual(expect.stringMatching(/^объединен/))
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

  it('ignores the words a sentence is held together with', () => {
    const overlap = evidenceOverlap('который также является поэтому', PAGE)
    expect(overlap.empty).toBe(true)
  })

  it('has nothing to mark in an empty fragment and does not divide by zero', () => {
    expect(evidenceOverlap('объединение', '')).toMatchObject({ empty: true, trivial: false })
  })
})
