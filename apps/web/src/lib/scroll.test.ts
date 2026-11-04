import { describe, expect, it } from 'vitest'

import { atEnd, followOnLoad, moreBelow, revealInBox } from './scroll'

describe('followOnLoad', () => {
  it('carries a reader who is at the top of a fresh dialogue', () => {
    // A new dialogue opens at its latest turn.
    expect(followOnLoad(0, 900, 900)).toBe(true)
  })

  it('leaves a reader where a reload restored them', () => {
    // 3000 of 5286 in a 900 window: they were reading the middle.
    expect(followOnLoad(3000, 5286, 900)).toBe(false)
  })

  it('still follows a reader who was already at the end', () => {
    expect(followOnLoad(4386, 5286, 900)).toBe(true)
  })

  it('calls the last few hundred pixels the end', () => {
    expect(atEnd(4300, 5286, 900)).toBe(true)
    expect(atEnd(4000, 5286, 900)).toBe(false)
  })
})

describe('moreBelow', () => {
  it('says nothing about a box that fits its content', () => {
    expect(moreBelow({ scrollTop: 0, clientHeight: 400, scrollHeight: 400 })).toBe(false)
  })

  it('forgives the rounding of a fractional device pixel ratio', () => {
    // A box that fits exactly can measure 401 against 400 and must not claim to be cut.
    expect(moreBelow({ scrollTop: 0, clientHeight: 400, scrollHeight: 401 })).toBe(false)
  })

  it('sees text under the bottom edge', () => {
    expect(moreBelow({ scrollTop: 0, clientHeight: 400, scrollHeight: 800 })).toBe(true)
  })

  it('stops saying it once the reader has reached the end', () => {
    expect(moreBelow({ scrollTop: 400, clientHeight: 400, scrollHeight: 800 })).toBe(false)
  })

  it('says it again when the reader scrolls back up', () => {
    expect(moreBelow({ scrollTop: 100, clientHeight: 400, scrollHeight: 800 })).toBe(true)
  })
})

describe('revealInBox', () => {
  const box = { top: 100, bottom: 400 }

  it('leaves a row that is already visible alone', () => {
    expect(revealInBox(box, { top: 200, bottom: 230 }, 0)).toBe(0)
  })

  it('scrolls just far enough to show a row under the bottom edge', () => {
    // 40px of the row is under the edge; the extra 4 is the margin that keeps it off it.
    expect(revealInBox(box, { top: 380, bottom: 420 }, 0)).toBe(24)
  })

  it('scrolls back for a row above the top edge, in the negative direction', () => {
    expect(revealInBox(box, { top: 80, bottom: 110 }, 200)).toBe(176)
  })
})
