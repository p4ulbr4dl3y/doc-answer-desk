import { describe, expect, it } from 'vitest'

import type { Page } from '@/api/types'
import type { Block, TableCell, TableRow } from './document'
import { countHits, highlight, pageBlocks, withoutLeadingTitle } from './document'

function tableOf(block: Block | undefined): { rows: TableRow[] } {
  if (!block || block.kind !== 'table') throw new Error('expected a table')
  return block
}

function cell(rows: TableRow[], row: number, column: number): TableCell {
  const value = rows[row]?.cells[column]
  if (!value) throw new Error(`no cell ${row},${column}`)
  return value
}

function page(blocks: Page['blocks']): Page {
  return { index: 0, width: 1654, height: 2338, blocks }
}

function block(type: string, overrides: Partial<Page['blocks'][number]> = {}) {
  return {
    block_id: `${type}-1`,
    type,
    text: '',
    bbox: null,
    tables: [],
    ...overrides,
  }
}

describe('pageBlocks', () => {
  it('reads titles as headings and text as paragraphs', () => {
    const blocks = pageBlocks(
      page([
        block('title', { text: 'Акт обследования' }),
        block('text', { text: 'Лесных насаждений парка.' }),
      ]),
    )
    expect(blocks).toEqual([
      { kind: 'heading', text: 'Акт обследования', id: 'title-1' },
      { kind: 'paragraph', text: 'Лесных насаждений парка.', id: 'text-1' },
    ])
  })

  it('strips layout markup but keeps the words', () => {
    const blocks = pageBlocks(page([block('text', { text: 'Учреждения <MERGE> края' })]))
    expect(blocks).toEqual([{ kind: 'paragraph', text: 'Учреждения  края', id: 'text-1' }])
  })

  it('skips running furniture and images', () => {
    const blocks = pageBlocks(
      page([
        block('header', { text: 'Приказ № 912' }),
        block('footer', { text: 'www.mnr.gov.ru' }),
        block('page_number', { text: '1' }),
        block('figure', { text: '' }),
      ]),
    )
    expect(blocks).toEqual([])
  })

  it('renders structured tables, not the raw markup the block also carries', () => {
    const blocks = pageBlocks(
      page([
        block('table', {
          text: '<table><tr><td>A</td></tr></table>',
          tables: [
            {
              rows: [
                {
                  cells: [
                    { text: 'Порода', rowspan: 1, colspan: 1, header: true },
                    { text: 'Клен', rowspan: 1, colspan: 2, header: false },
                  ],
                },
              ],
            },
          ],
        }),
      ]),
    )
    const rows = tableOf(blocks[0]).rows
    // The server already unescaped and trimmed every cell: the client must not redo it.
    expect(rows).toEqual([
      {
        header: false,
        cells: [
          { text: 'Порода', rowspan: 1, colspan: 1, header: true },
          { text: 'Клен', rowspan: 1, colspan: 2, header: false },
        ],
      },
    ])
    expect(cell(rows, 0, 1)).toMatchObject({ text: 'Клен', colspan: 2 })
  })

  it('marks a row of header cells as a header', () => {
    const blocks = pageBlocks(
      page([
        block('table', {
          tables: [
            {
              rows: [
                {
                  cells: [
                    { text: 'Порода', rowspan: 1, colspan: 1, header: true },
                    { text: 'Изъяны', rowspan: 1, colspan: 1, header: true },
                  ],
                },
              ],
            },
          ],
        }),
      ]),
    )
    expect(tableOf(blocks[0]).rows[0]?.header).toBe(true)
  })

  it('drops a row whose cells are all empty', () => {
    const blocks = pageBlocks(
      page([
        block('table', {
          tables: [{ rows: [{ cells: [{ text: '', rowspan: 1, colspan: 2, header: true }] }] }],
        }),
      ]),
    )
    expect(blocks).toEqual([])
  })
})

describe('highlight', () => {
  it('finds matches regardless of case', () => {
    expect(highlight('Опасный наклон и опасный слом', 'ОПАСНЫЙ')).toEqual([
      { text: 'Опасный', hit: true },
      { text: ' наклон и ', hit: false },
      { text: 'опасный', hit: true },
      { text: ' слом', hit: false },
    ])
  })

  it('ignores a one-letter query', () => {
    expect(highlight('текст', 'т')).toEqual([{ text: 'текст', hit: false }])
  })
})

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
})

describe('withoutLeadingTitle', () => {
  it('drops a heading that repeats the page title', () => {
    const blocks: Block[] = [
      { kind: 'heading', text: 'Памятка для граждан' },
      { kind: 'paragraph', text: 'Приветствуем.' },
    ]
    expect(withoutLeadingTitle(blocks, 'ПАМЯТКА для граждан')).toEqual([
      { kind: 'paragraph', text: 'Приветствуем.' },
    ])
  })

  it('keeps a heading that adds information', () => {
    const blocks: Block[] = [{ kind: 'heading', text: 'Раздел 1' }]
    expect(withoutLeadingTitle(blocks, 'Памятка')).toEqual(blocks)
  })
})
