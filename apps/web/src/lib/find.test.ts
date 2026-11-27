import { describe, expect, it } from 'vitest'

import type { Block } from './document'
import { countHits, findMatches, firstHitRow } from './find'

describe('countHits', () => {
  it('counts inside paragraphs and table cells', () => {
    const blocks: Block[] = [
      { kind: 'paragraph', text: 'наклон' },
      {
        kind: 'table',
        rows: [
          {
            header: false,
            cells: [{ text: 'наклон', colspan: 1, rowspan: 1, header: false }],
          },
        ],
      },
    ]
    expect(countHits(blocks, 'наклон')).toBe(2)
  })

  it('counts each word of a phrase once per occurrence', () => {
    const blocks: Block[] = [{ kind: 'paragraph', text: 'наклон и наклон' }]
    expect(countHits(blocks, 'наклон слом')).toBe(2)
  })
})

describe('findMatches', () => {
  it('gives every match its block and its table row', () => {
    // A count was enough while the bar could only say how many there are. A search that
    // sends the reader somewhere needs the place: which block, and which row of a table.
    const blocks: Block[] = [
      { kind: 'paragraph', text: 'аренда' },
      {
        kind: 'table',
        rows: [
          { header: true, cells: [{ text: 'Статья', colspan: 1, rowspan: 1, header: true }] },
          { header: false, cells: [{ text: 'Аренда', colspan: 1, rowspan: 1, header: false }] },
          { header: false, cells: [{ text: 'Свет', colspan: 1, rowspan: 1, header: false }] },
          { header: false, cells: [{ text: 'Аренда', colspan: 1, rowspan: 1, header: false }] },
        ],
      },
    ]

    expect(findMatches(blocks, 'аренда')).toEqual([
      { block: 0, row: null },
      { block: 1, row: 1 },
      { block: 1, row: 3 },
    ])
  })

  it('agrees with the count it replaced', () => {
    const blocks: Block[] = [
      { kind: 'paragraph', text: 'ндс и ндс' },
      {
        kind: 'table',
        rows: [{ header: false, cells: [{ text: 'ндс', colspan: 1, rowspan: 1, header: false }] }],
      },
    ]

    expect(findMatches(blocks, 'ндс')).toHaveLength(countHits(blocks, 'ндс'))
  })

  it('finds nothing for a query too short to be a word', () => {
    expect(findMatches([{ kind: 'paragraph', text: 'аренда' }], 'а')).toEqual([])
  })
})

describe('firstHitRow', () => {
  const rows = (texts: string[]) =>
    texts.map((text) => ({ cells: [{ text, colspan: 1, rowspan: 1, header: false }] }))

  it('names the row a search should open for', () => {
    // A hit outside the six rows a table shows used to be a mark the reader could not see.
    expect(firstHitRow(rows(['Аренда', 'Свет', 'Аренда помещения']), 'аренда')).toBe(0)
    expect(firstHitRow(rows(['Свет', 'Вода', 'Аренда помещения']), 'аренда')).toBe(2)
  })

  it('says nothing when the query is not in the table', () => {
    expect(firstHitRow(rows(['Свет', 'Вода']), 'аренда')).toBeNull()
  })
})
