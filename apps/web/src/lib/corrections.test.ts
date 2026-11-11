import { describe, expect, it } from 'vitest'

import type { Page, PageBlock } from '@/api/types'

import {
  addBlock,
  insertRegionBlock,
  isDirty,
  moveBlock,
  removeBlock,
  setText,
  setType,
  toDraft,
  toLayoutBody,
} from './corrections'

function block(id: string, text: string, type = 'text'): PageBlock {
  return { block_id: id, type, text, text_plain: text, bbox: [0, 0, 100, 20], tables: [] }
}

function page(blocks: PageBlock[] = [block('a', 'первый'), block('b', 'второй')]): Page {
  return { index: 3, width: 1000, height: 1400, blocks }
}

describe('page drafts', () => {
  it('opens the page as it is read, with the revision it was read at', () => {
    const draft = toDraft(page(), 2)
    expect(draft.revision).toBe(2)
    expect(draft.blocks.map((item) => item.text)).toEqual(['первый', 'второй'])
    expect(draft.blocks[0]?.bbox).toEqual([0, 0, 100, 20])
  })

  it('moves a block by position and clamps at both ends', () => {
    const draft = toDraft(page(), 0)
    expect(moveBlock(draft, 'b', 0).blocks.map((item) => item.id)).toEqual(['b', 'a'])
    expect(moveBlock(draft, 'a', -5).blocks.map((item) => item.id)).toEqual(['a', 'b'])
    expect(moveBlock(draft, 'a', 99).blocks.map((item) => item.id)).toEqual(['b', 'a'])
    expect(moveBlock(draft, 'нет-такого', 0)).toBe(draft)
  })

  it('is dirty only when the reading would actually change', () => {
    const source = page()
    expect(isDirty(toDraft(source, 0), source)).toBe(false)
    expect(isDirty(setText(toDraft(source, 0), 'a', 'другое'), source)).toBe(true)
    expect(isDirty(setType(toDraft(source, 0), 'a', 'header'), source)).toBe(true)
    expect(isDirty(removeBlock(toDraft(source, 0), 'a'), source)).toBe(true)
  })

  it('sends the whole page with the revision, keeping the block ids', () => {
    const source = page()
    const draft = setText(toDraft(source, 4), 'b', 'исправлено')
    expect(toLayoutBody(draft)).toEqual({
      page: {
        index: 3,
        width: 1000,
        height: 1400,
        blocks: [
          { block_id: 'a', type: 'text', text: 'первый', bbox: [0, 0, 100, 20], tables: [] },
          { block_id: 'b', type: 'text', text: 'исправлено', bbox: [0, 0, 100, 20], tables: [] },
        ],
      },
      expected_revision: 4,
    })
  })

  it('survives an emptied page: nothing left is a version too', () => {
    const source = page([block('a', 'мусор')])
    expect(toLayoutBody(removeBlock(toDraft(source, 0), 'a')).page.blocks).toEqual([])
  })

  it('adds a block back to a page somebody emptied', () => {
    const emptied = removeBlock(toDraft(page(), 0), 'a')
    const draft = addBlock(emptied, 'new-1', 'вернули')

    expect(draft.blocks.map((item) => [item.id, item.type, item.text])).toEqual([
      ['b', 'text', 'второй'],
      ['new-1', 'text', 'вернули'],
    ])
  })

  it('inserts region block in vertical reading order by y0', () => {
    const b1 = {
      block_id: 'b1',
      type: 'text',
      text: 'верх',
      text_plain: 'верх',
      bbox: [0, 50, 100, 100],
      tables: [],
    }
    const b2 = {
      block_id: 'b2',
      type: 'text',
      text: 'низ',
      text_plain: 'низ',
      bbox: [0, 300, 100, 350],
      tables: [],
    }
    const p = page([b1, b2])
    const draft = toDraft(p, 0)

    const updated = insertRegionBlock(draft, 'mid', 'title', 'середина', {
      x0: 10,
      y0: 150,
      x1: 90,
      y1: 200,
    })

    expect(updated.blocks.map((b) => b.id)).toEqual(['b1', 'mid', 'b2'])
    expect(updated.blocks[1]?.text).toBe('середина')
    expect(updated.blocks[1]?.type).toBe('title')
    expect(updated.blocks[1]?.bbox).toEqual([10, 150, 90, 200])
  })
})
