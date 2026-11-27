import { describe, expect, it } from 'vitest'

import { ACTIVE_LINE, indexWorthIt, pickActive, readingLine } from './toc'

/** A turn's window position: `top` is where its first line is. */
const at = (seq: number, top: number) => ({ seq, top })

describe('pickActive', () => {
  it('names nothing while the first question is still below the line', () => {
    // The reader is at the top of the dialogue: no question has been entered yet.
    expect(pickActive([at(1, 300), at(3, 600)])).toBeNull()
  })

  it('marks the question whose turn has crossed the line', () => {
    expect(pickActive([at(1, -400), at(3, 90), at(5, 480)])).toBe(3)
  })

  it('keeps the last question marked at the end of the dialogue', () => {
    // Everything scrolled above the line: the reader is in the last answer.
    expect(pickActive([at(1, -900), at(3, -400), at(5, 40)])).toBe(5)
  })

  it('treats a turn on the line itself as reached', () => {
    expect(pickActive([at(1, ACTIVE_LINE)])).toBe(1)
  })

  it('believes the document order it is handed, not the numbers', () => {
    // An out-of-order list is a bug in the page; it must not be repaired silently.
    expect(pickActive([at(5, -10), at(1, 200)])).toBe(5)
  })

  it('survives a turn that is not on the page', () => {
    // An unrendered turn sits at infinity, so it can never be the one you are in.
    expect(pickActive([at(1, -50), at(3, Number.POSITIVE_INFINITY)])).toBe(1)
  })

  it('has nothing to say about an empty index', () => {
    expect(pickActive([])).toBeNull()
  })
})

describe('readingLine', () => {
  it('puts the line a third of the way down a normal window', () => {
    expect(readingLine(900)).toBe(300)
  })

  it('never puts the line under the sticky header', () => {
    // A short window must not make the line climb into the masthead.
    expect(readingLine(240)).toBe(ACTIVE_LINE)
    expect(readingLine(120)).toBe(ACTIVE_LINE)
  })
})

describe('indexWorthIt', () => {
  it('never draws an index for dialogues with fewer than three questions', () => {
    // One or two questions is trivial; the map repeats the territory.
    expect(indexWorthIt(1, 10, 900)).toBe(false)
    expect(indexWorthIt(1, 5000, 900)).toBe(false)
    expect(indexWorthIt(2, 620, 900)).toBe(false)
    expect(indexWorthIt(2, 5000, 900)).toBe(false)
    expect(indexWorthIt(0, 0, 900)).toBe(false)
  })

  it('lets the window decide for three and four', () => {
    // Three short exchanges are on screen: the map repeats the territory.
    expect(indexWorthIt(3, 620, 900)).toBe(false)
    // Three answers that run past the window are what an index is for.
    expect(indexWorthIt(3, 1400, 900)).toBe(true)
    // The edge belongs to the territory: a dialogue exactly a window tall still fits.
    expect(indexWorthIt(3, 900, 900)).toBe(false)
    expect(indexWorthIt(4, 800, 900)).toBe(false)
    expect(indexWorthIt(4, 1200, 900)).toBe(true)
  })

  it('always indexes five or more', () => {
    expect(indexWorthIt(5, 400, 900)).toBe(true)
    expect(indexWorthIt(25, 100, 4000)).toBe(true)
  })
})
