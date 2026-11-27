// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'

import {
  clampInFigure,
  coverOwnCard,
  figurePopoverAnchor,
  panelAnchor,
  panelShift,
  roomAround,
  stickyTopInset,
  tooltipPosition,
} from './popover'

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

  it('does not count the sticky masthead as room', () => {
    // 107px above the card, but the first 57 of them belong to the header: a panel that
    // takes them slides under the chrome, and the field at its top leaves the window.
    expect(roomAround(box(107, 460, 500), 416, 57)).toEqual({ side: 'up', size: 34 })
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

  it('stops at the chrome instead of the window top when it covers the card', () => {
    const short = box(40, 200, 300)
    const panel = coverOwnCard(short, roomAround(short, 416, 57), 416, 57)
    expect(panel).toEqual({ side: 'over', size: 127 })
    expect(200 - panel.size).toBe(73) // 57px masthead, 16px gap
  })

  it('grows upwards from the card bottom, so the field stays on screen', () => {
    const short = box(40, 200, 300)
    const panel = coverOwnCard(short, roomAround(short))
    expect(panel).toEqual({ side: 'over', size: 184 })
    // Bottom of the panel is the bottom of the card, and it starts 16px into the window.
    expect(200 - panel.size).toBe(16)
  })
})

describe('stickyTopInset', () => {
  function header(position: string, bottom: number): HTMLElement {
    const node = document.createElement('header')
    node.style.position = position
    node.style.top = '0'
    node.getBoundingClientRect = () =>
      ({ top: 0, bottom, left: 0, right: 0, width: 0, height: bottom }) as DOMRect
    document.body.append(node)
    return node
  }

  it('measures the masthead that is pinned to the top', () => {
    header('sticky', 57)
    expect(stickyTopInset()).toBe(57)
  })

  it('measures stacked sticky chrome under the masthead', () => {
    header('sticky', 56)
    const toolbar = document.createElement('div')
    toolbar.setAttribute('data-sticky-chrome', 'true')
    toolbar.style.position = 'sticky'
    toolbar.getBoundingClientRect = () =>
      ({ top: 56, bottom: 104, left: 0, right: 0, width: 0, height: 48 }) as DOMRect
    document.body.append(toolbar)
    expect(stickyTopInset()).toBe(104)
  })

  afterEach(() => document.body.replaceChildren())

  it('ignores headers that do not pin to the window top', () => {
    const scrolled = header('sticky', 57)
    scrolled.getBoundingClientRect = () => ({ top: 400, bottom: 457 }) as DOMRect
    header('static', 30)
    expect(stickyTopInset()).toBe(0)
  })
})

describe('panelAnchor', () => {
  it('aligns to the right of trigger even when row is narrow', () => {
    const trigger = { right: 800 } as DOMRect
    const row = { width: 250, right: 900 } as DOMRect
    const anchor = panelAnchor(trigger, row, 1200, 352)
    expect(anchor.offset).toBe(100)
    expect(anchor.width).toBe(352)
  })

  it('shifts rightwards to avoid overflowing viewport left edge', () => {
    const trigger = { right: 200 } as DOMRect
    const row = { width: 350, right: 350 } as DOMRect
    const anchor = panelAnchor(trigger, row, 360, 352)
    expect(anchor.width).toBe(328)
    expect(anchor.offset).toBe(6)
  })
})

describe('panelShift', () => {
  it('leaves a panel that already fits alone', () => {
    expect(panelShift(400, 176, 1280)).toBe(0)
  })

  it('slides a panel back from the right edge of the window', () => {
    expect(panelShift(1240, 176, 1280)).toBe(-144)
  })

  it('slides a panel in from the left edge instead of letting it start outside', () => {
    expect(panelShift(4, 176, 1280)).toBe(4)
  })

  it('stops at the left margin for a panel wider than the window', () => {
    expect(panelShift(300, 1400, 1280)).toBe(-292)
  })

  it('says nothing about a panel that has not been measured', () => {
    expect(panelShift(0, 0, 1280)).toBe(0)
  })
})

describe('tooltipPosition', () => {
  it('places the tooltip below and right of the cursor when there is room', () => {
    expect(
      tooltipPosition(
        { x: 100, y: 120 },
        { width: 200, height: 100 },
        { width: 1200, height: 900 },
      ),
    ).toEqual({ left: 114, top: 134, maxHeight: 884 })
  })

  it('flips left and up near the bottom-right viewport edge without overflowing', () => {
    const pos = tooltipPosition(
      { x: 1180, y: 880 },
      { width: 220, height: 160 },
      { width: 1200, height: 900 },
    )
    expect(pos.left).toBe(1180 - 220 - 14)
    expect(pos.top).toBe(880 - 160 - 14)
    expect(pos.left).toBeGreaterThanOrEqual(8)
    expect(pos.top).toBeGreaterThanOrEqual(8)
  })
})

describe('figurePopoverAnchor', () => {
  it('clamps narrow popovers horizontally inside the figure width', () => {
    const style = figurePopoverAnchor({ x: 0.72, y: 0.2, height: 0.1 }, false)
    expect(style.left).toBe('max(0.5rem, min(72.00%, calc(100% - 20.5rem)))')
    expect(style.top).toBe('31.00%')
  })

  it('anchors above with bottom percentage when the region is in the lower half', () => {
    const style = figurePopoverAnchor({ x: 0.05, y: 0.7, height: 0.1 }, true)
    expect(style.left).toBe('0.5rem')
    expect(style.bottom).toBe('31.00%')
  })
})

describe('clampInFigure', () => {
  it('pulls a figure popover inside horizontal and vertical offsetParent bounds', () => {
    const figure = document.createElement('figure')
    const el = document.createElement('div')
    figure.append(el)
    Object.defineProperty(figure, 'clientWidth', { value: 320, configurable: true })
    Object.defineProperty(figure, 'clientHeight', { value: 400, configurable: true })
    Object.defineProperty(el, 'offsetParent', { value: figure, configurable: true })
    Object.defineProperty(el, 'offsetLeft', { value: 240, configurable: true })
    Object.defineProperty(el, 'offsetTop', { value: -12, configurable: true })
    Object.defineProperty(el, 'offsetWidth', { value: 120, configurable: true })
    Object.defineProperty(el, 'offsetHeight', { value: 200, configurable: true })
    clampInFigure(el)
    expect(el.style.left).toBe('192px')
    expect(el.style.top).toBe('8px')
  })
})
