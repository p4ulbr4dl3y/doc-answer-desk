import { describe, expect, it } from 'vitest'

import { PANE_FOOT, PANE_MIN, paneHeight, panePull } from './split'

describe('paneHeight', () => {
  it('reaches the window bottom from wherever the split starts', () => {
    // 900-pixel window, the head costs 366 of them, and the panes take the rest.
    expect(paneHeight(366, 900)).toBe(900 - PANE_FOOT - 366)
    // The same head on a taller window is a taller pane, not a fraction.
    expect(paneHeight(366, 1200)).toBe(1200 - PANE_FOOT - 366)
  })

  it('leaves the same gap under the panes whatever the head costs', () => {
    const short = paneHeight(200, 900)
    const tall = paneHeight(400, 900)
    expect(200 + short + PANE_FOOT).toBe(900)
    expect(400 + tall + PANE_FOOT).toBe(900)
  })

  it('does not turn a pane into a letterbox on a short window', () => {
    // A 400-pixel window with a 300-pixel head leaves 84 pixels; the page scrolls instead.
    expect(paneHeight(300, 400)).toBe(PANE_MIN)
  })

  it('survives a measurement it cannot make', () => {
    expect(paneHeight(Number.NaN, 900)).toBe(PANE_MIN)
    expect(paneHeight(100, Number.NaN)).toBe(PANE_MIN)
  })
})

describe('panePull', () => {
  it('cancels the page padding so it is not a second foot under the panes', () => {
    // The 1184-pixel window measured 866-pixel panes and left 80 px of empty table: 16 of
    // the pane's own foot and 64 of the page's padding counted twice.
    // Panes from 302 down to the foot, and the page's 64 px pulled up under them instead of
    // standing as empty table beneath.
    const pad = 64
    expect(302 + paneHeight(302, 1184) + PANE_FOOT).toBe(1184)
    expect(panePull(pad)).toBe(-64)
  })

  it('never adds room where the page has no padding', () => {
    expect(panePull(0)).toBe(0)
    expect(panePull(-20)).toBe(0)
  })
})
