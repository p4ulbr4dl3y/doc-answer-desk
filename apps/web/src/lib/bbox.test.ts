import { describe, expect, it } from 'vitest'

import { bboxFraction, scaleBBox } from './bbox'

const PAGE = { width: 1000, height: 2000 }

describe('bboxFraction', () => {
  it('turns a page-frame box into fractions of the page', () => {
    expect(bboxFraction([100, 200, 300, 500], PAGE)).toEqual({
      x: 0.1,
      y: 0.1,
      width: 0.2,
      height: 0.15,
    })
  })

  it('orders the corners when OCR stored them reversed', () => {
    expect(bboxFraction([300, 500, 100, 200], PAGE)).toEqual(
      bboxFraction([100, 200, 300, 500], PAGE),
    )
  })

  it('clamps a box that overruns the page instead of painting outside', () => {
    expect(bboxFraction([-50, -100, 1200, 2100], PAGE)).toEqual({
      x: 0,
      y: 0,
      width: 1,
      height: 1,
    })
  })

  it('refuses geometry it cannot place', () => {
    expect(bboxFraction(null, PAGE)).toBeNull()
    expect(bboxFraction([0, 0, 10], PAGE)).toBeNull()
    expect(bboxFraction([0, 0, Number.NaN, 10], PAGE)).toBeNull()
    expect(bboxFraction([100, 100, 100, 200], PAGE)).toBeNull()
    expect(bboxFraction([0, 0, 10, 10], { width: 0, height: 0 })).toBeNull()
  })
})

describe('scaleBBox', () => {
  it('keeps the same fraction whatever size the page was rendered at', () => {
    const bbox = [100, 200, 300, 500] as const
    const small = scaleBBox(bbox, PAGE, { width: 500, height: 1000 })
    const large = scaleBBox(bbox, PAGE, { width: 2000, height: 4000 })

    expect(small).toEqual({ x: 50, y: 100, width: 100, height: 150 })
    expect(large).toEqual({ x: 200, y: 400, width: 400, height: 600 })
  })

  it('measures against the raster, not against a stored DPI', () => {
    // The same page rendered with a non-square long side: the fractions stay the same.
    const bbox = [0, 0, 500, 500] as const
    const stretched = scaleBBox(bbox, PAGE, { width: 300, height: 800 })

    expect(stretched).toEqual({ x: 0, y: 0, width: 150, height: 200 })
  })

  it('refuses a raster without size', () => {
    expect(scaleBBox([0, 0, 10, 10], PAGE, { width: 0, height: 100 })).toBeNull()
  })
})
