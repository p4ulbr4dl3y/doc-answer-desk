import { describe, expect, it } from 'vitest'

import { ACTIVE_LINE, pickActive, readingLine } from './toc'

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
