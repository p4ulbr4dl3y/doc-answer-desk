import { describe, expect, it } from 'vitest'

import type { Page, PageBlock } from '@/api/types'

import { DOUBT_NOTE, DOUBT_ORDER, doubtWords, doubtsOf, pageDoubts } from './review'

const SIZE = 1000

function block(overrides: Partial<PageBlock> & { bbox?: number[] | null } = {}): PageBlock {
  return {
    block_id: overrides.block_id ?? 'b',
    type: overrides.type ?? 'text',
    text: overrides.text ?? 'строка',
    bbox: 'bbox' in overrides ? (overrides.bbox ?? null) : [100, 100, 900, 160],
    tables: [],
  }
}

/** Lines stacked with gaps: a page whose rows the cut can separate. */
function rows(count: number, start = 0): PageBlock[] {
  return Array.from({ length: count }, (_, index) =>
    block({
      block_id: `r${start + index}`,
      bbox: [100, 100 + index * 120, 900, 160 + index * 120],
    }),
  )
}

function page(blocks: PageBlock[], index = 0): Page {
  return { index, width: SIZE, height: SIZE, blocks }
}

describe('pageDoubts', () => {
  it('says nothing about a page the cut can read', () => {
    const columns = page([
      block({ bbox: [100, 100, 480, 300], text: 'левая колонка' }),
      block({ bbox: [520, 100, 900, 300], text: 'правая колонка' }),
      block({ bbox: [100, 320, 480, 520], text: 'и ещё' }),
    ])
    expect(pageDoubts(columns)).toEqual([])
  })

  it('flags a page whose banner closes every band', () => {
    // Two columns plus one picture over the gutter: nothing separates the lines, so the
    // chunker falls back to a y-sort and reads across both columns.
    const mixed = page([
      block({ bbox: [100, 100, 480, 300] }),
      block({ bbox: [520, 120, 900, 320] }),
      block({ bbox: [100, 340, 480, 540] }),
      block({ bbox: [520, 360, 900, 560] }),
      block({ bbox: [100, 250, 900, 360], type: 'figure', text: '' }),
    ])
    expect(pageDoubts(mixed)).toEqual(['order'])
  })

  it('leaves a dense single column alone: no band, and nothing to mix', () => {
    // Paragraphs 30px apart leave no 2% band, but every line spans the same width, so a
    // y-sort reads them in order. Flagging this page is the noise the report exists to avoid.
    const dense = page(
      Array.from({ length: 4 }, (_, index) =>
        block({ block_id: `d${index}`, bbox: [100, 100 + index * 190, 900, 260 + index * 190] }),
      ),
    )
    expect(pageDoubts(dense)).toEqual([])
  })

  it('leaves a sparse page alone: with two lines no order can be wrong', () => {
    const sparse = page([
      block({ bbox: [100, 100, 900, 200], type: 'title', text: 'Акт' }),
      block({ bbox: [100, 300, 900, 400] }),
    ])
    expect(pageDoubts(sparse)).toEqual([])
  })

  it('flags a boilerplate block that carries a sentence', () => {
    const sentence = block({
      type: 'header',
      text:
        'Федеральное государственное автономное образовательное учреждение высшего ' +
        'образования, его филиалы и представительства в субъектах Российской Федерации',
    })
    expect(pageDoubts(page([sentence, ...rows(3)]))).toEqual(['text'])
  })

  it('accepts a running head of a few words', () => {
    const running = block({ type: 'header', text: 'Приказ № 42 от 3 марта' })
    expect(pageDoubts(page([running, ...rows(3)]))).toEqual([])
  })

  it('flags a block without coordinates: its page has no geometry at all', () => {
    expect(pageDoubts(page([block({ bbox: null }), ...rows(3)]))).toEqual(['boxes'])
  })

  it('flags an empty page before anything else', () => {
    expect(pageDoubts(page([]))).toEqual(['empty'])
  })

  it('puts the worst reason first', () => {
    const sentence = block({ type: 'footer', text: 'x'.repeat(200), bbox: null })
    const mixed = page([
      sentence,
      block({ bbox: [100, 100, 480, 300] }),
      block({ bbox: [520, 100, 900, 300] }),
    ])
    expect(pageDoubts(mixed)).toEqual(['text', 'boxes'])
  })
})

describe('doubtsOf', () => {
  it('lists only the pages with a reason, worst first', () => {
    const clean = page(rows(2), 0)
    const empty = page([], 1)
    const missing = page([block({ bbox: null }), ...rows(3)], 2)
    const text = page([block({ type: 'header', text: 'y'.repeat(130) }), ...rows(3)], 3)
    expect(doubtsOf([clean, empty, missing, text])).toEqual([
      { index: 1, reasons: ['empty'] },
      { index: 3, reasons: ['text'] },
      { index: 2, reasons: ['boxes'] },
    ])
  })
})

describe('doubtWords', () => {
  it('reads in the order the report uses, not the order it was asked', () => {
    expect(doubtWords(['boxes', 'order'])).toBe('порядок · рамки')
  })

  it('has one sentence per reason', () => {
    expect(Object.keys(DOUBT_NOTE).sort()).toEqual([...DOUBT_ORDER].sort())
    expect(new Set(Object.values(DOUBT_NOTE)).size).toBe(DOUBT_ORDER.length)
  })
})
