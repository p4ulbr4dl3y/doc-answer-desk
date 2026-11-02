// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'

import { coverOwnCard, roomAround } from './popover'

/** A box measured in a window of the given height. jsdom has no layout, so it is faked. */
function box(top: number, bottom: number, windowHeight: number): DOMRect {
  Object.defineProperty(window, 'innerHeight', { value: windowHeight, configurable: true })
  return { top, bottom, left: 0, right: 0, width: 0, height: bottom - top } as DOMRect
}

describe('roomAround', () => {
  it('opens upwards and keeps its own size on a tall window', () => {
    expect(roomAround(box(600, 700, 900))).toEqual({ side: 'up', size: 416 })
  })

  it('opens downwards when the room below is the roomier side', () => {
    expect(roomAround(box(100, 200, 900))).toEqual({ side: 'down', size: 416 })
  })

  it('never asks for more height than the side it opens on has', () => {
    // 179px above is all there is: a panel with a floor would hang out of the window.
    expect(roomAround(box(195, 585, 502))).toEqual({ side: 'up', size: 179 })
  })

  it('is zero, not a lie, when the card fills the window', () => {
    expect(roomAround(box(0, 400, 401)).size).toBe(0)
  })
})

describe('coverOwnCard', () => {
  it('leaves a roomy side alone', () => {
    const room = { side: 'up' as const, size: 300 }
    expect(coverOwnCard(box(600, 700, 900), room)).toEqual(room)
  })

  it('takes the card place when neither side holds a chooser', () => {
    const tall = box(195, 585, 502)
    expect(coverOwnCard(tall, roomAround(tall))).toEqual({ side: 'over', size: 416 })
  })

  it('grows upwards from the card bottom, so the field stays on screen', () => {
    const short = box(40, 200, 300)
    const panel = coverOwnCard(short, roomAround(short))
    expect(panel).toEqual({ side: 'over', size: 184 })
    // Bottom of the panel is the bottom of the card, and it starts 16px into the window.
    expect(200 - panel.size).toBe(16)
  })
})
