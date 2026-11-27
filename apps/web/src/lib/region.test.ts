import { describe, expect, it } from 'vitest'

import { MIN_REGION_FRACTION, regionBox, regionDraft } from './region'

const PAGE = { width: 1000, height: 2000 }

describe('regionBox', () => {
  it('turns a drag into the page units the engine reads', () => {
    const box = regionBox(PAGE, { x: 0.1, y: 0.2 }, { x: 0.3, y: 0.5 })

    expect(box).toEqual({ x0: 100, y0: 400, x1: 300, y1: 1000 })
  })

  it('does not care which corner the drag started from', () => {
    const forward = regionBox(PAGE, { x: 0.1, y: 0.2 }, { x: 0.3, y: 0.5 })
    const backward = regionBox(PAGE, { x: 0.3, y: 0.5 }, { x: 0.1, y: 0.2 })

    expect(backward).toEqual(forward)
  })

  it('refuses a slip of the hand', () => {
    const slip = MIN_REGION_FRACTION / 2

    expect(regionBox(PAGE, { x: 0.5, y: 0.5 }, { x: 0.5 + slip, y: 0.5 + slip })).toBeNull()
  })

  it('refuses a page that has no size yet', () => {
    expect(regionBox({ width: 0, height: 0 }, { x: 0.1, y: 0.1 }, { x: 0.4, y: 0.4 })).toBeNull()
  })
})

describe('regionDraft', () => {
  it('keeps the text, the type and the place', () => {
    const blocks = regionDraft(
      [
        {
          id: 'r0',
          type: 'text',
          text: 'выручка 2025',
          confidence: 0.9,
          bbox: { x0: 10, y0: 20, x1: 30, y1: 40 },
          tables: [],
        },
      ],
      '4:1200',
    )

    expect(blocks).toEqual([
      {
        id: '4:1200-0',
        type: 'text',
        text: 'выручка 2025',
        bbox: [10, 20, 30, 40],
        tables: [],
      },
    ])
  })

  it('mints one id per line, so two reads of one region cannot collide', () => {
    const line = {
      id: 'r0',
      type: 'text' as const,
      text: 'строка',
      bbox: null,
      confidence: 0.9,
      tables: [],
    }

    const first = regionDraft([line], '4:1200')
    const second = regionDraft([line], '4:900')

    expect(first[0]?.id).not.toBe(second[0]?.id)
    expect(first[0]?.bbox).toBeNull()
  })

  it('says nothing about a region the engine could not read', () => {
    expect(regionDraft([], '4:1200')).toEqual([])
  })

  it('keeps an unknown type instead of guessing', () => {
    const [block] = regionDraft(
      [
        {
          id: 'r0',
          type: 'stamp' as never,
          text: 'копия верна',
          bbox: null,
          confidence: 1,
          tables: [],
        },
      ],
      '1:0',
    )

    expect(block?.type).toBe('stamp')
  })

  it('takes the blocks in the order the engine read them', () => {
    const blocks = regionDraft(
      [
        {
          id: 'a',
          type: 'text' as const,
          text: 'первая',
          bbox: null,
          confidence: 1,
          tables: [],
        },
        {
          id: 'b',
          type: 'text' as const,
          text: 'вторая',
          bbox: null,
          confidence: 1,
          tables: [],
        },
      ],
      '1:0',
    )

    expect(blocks.map((block) => block.text)).toEqual(['первая', 'вторая'])
  })
})
