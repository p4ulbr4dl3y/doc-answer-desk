// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'

import { alignPanes, topBlockIndex, visibleBlockId, type ScrollGuard } from './panes'

type Box = { id: string; top: number; height: number }

function rect(top: number, height: number, width = 300): DOMRect {
  return {
    top,
    bottom: top + height,
    height,
    left: 0,
    right: width,
    width,
    x: 0,
    y: top,
    toJSON: () => ({}),
  } as DOMRect
}

/**
 * A pane as the browser presents it: a block's viewport rectangle moves up by the pane's
 * own scroll, which is exactly the coordinate `alignPanes` reads.
 */
function pane(blocks: Box[]): HTMLElement {
  const node = document.createElement('div')
  node.getBoundingClientRect = () => rect(0, 400)
  for (const box of blocks) {
    const block = document.createElement('div')
    block.dataset.blockId = box.id
    block.getBoundingClientRect = () => rect(box.top - node.scrollTop, box.height)
    node.append(block)
  }
  return node
}

function guard(): ScrollGuard {
  return { current: { pane: null, top: 0 } }
}

describe('topBlockIndex', () => {
  it('finds the last block whose top has not passed the line', () => {
    const container = pane([
      { id: 'a', top: 0, height: 20 },
      { id: 'b', top: 40, height: 20 },
    ])
    const blocks = Array.from(container.querySelectorAll('[data-block-id]'))
    expect(topBlockIndex(blocks, 50)).toBe(1)
    expect(topBlockIndex(blocks, 10)).toBe(0)
  })
})

describe('alignPanes', () => {
  it('starts both panes together when the source is at its top', () => {
    const source = pane([{ id: 'a', top: 0, height: 100 }])
    const target = pane([{ id: 'a', top: 0, height: 100 }])
    target.scrollTop = 80
    const marker = guard()

    expect(alignPanes(source, target, 'back', 'scan', marker)).toBeNull()
    expect(target.scrollTop).toBe(0)
    expect(marker.current).toEqual({ pane: 'scan', top: 0 })
  })

  it('carries the same block to the reading line in the other pane', () => {
    const source = pane([
      { id: 'a', top: 0, height: 100 },
      { id: 'b', top: 100, height: 100 },
    ])
    const target = pane([
      { id: 'a', top: 0, height: 100 },
      { id: 'b', top: 300, height: 100 },
    ])
    source.scrollTop = 100
    const marker = guard()

    // Block b starts 200px lower on the scan; the line is just inside it on both sides.
    expect(alignPanes(source, target, 'forward', 'scan', marker)).toBe('b')
    expect(target.scrollTop).toBe(300)
    expect(marker.current.pane).toBe('scan')
  })

  it('falls back to the nearest block that exists on both sides', () => {
    const source = pane([
      { id: 'shared', top: 0, height: 40 },
      { id: 'only-text', top: 40, height: 20 },
    ])
    const target = pane([{ id: 'shared', top: 10, height: 20 }])
    source.scrollTop = 30

    // The scan has no `only-text`: the block before it is the one both sides share.
    expect(alignPanes(source, target, 'back', 'scan', guard())).toBe('shared')
    expect(target.scrollTop).toBe(16)
  })
})

describe('visibleBlockId', () => {
  it('returns the first block the line has not passed', () => {
    const container = pane([
      { id: 'a', top: 0, height: 20 },
      { id: 'b', top: 40, height: 20 },
    ])
    expect(visibleBlockId(container, 30)).toBe('b')
  })

  it('says nothing when there is no container', () => {
    expect(visibleBlockId(null, 0)).toBeNull()
  })
})
