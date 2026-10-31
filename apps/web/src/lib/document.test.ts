import { describe, expect, it } from 'vitest'

import type { Page } from '@/api/types'
import type { Block, TableCell, TableRow } from './document'
import {
  countHits,
  firstHeading,
  highlight,
  pageBlocks,
  parseDocument,
  trimOverlap,
} from './document'

const TABLE = `<table><tr><td>№ де рева</td><td>Порода</td><td>Изъяны</td></tr><tr><td>1</td><td>Клен</td><td>Опасный наклон,<br/>дупло</td></tr><tr><td colspan="2">ИТОГО</td><td>14.81</td></tr></table>`

function tableOf(block: Block | undefined): { rows: TableRow[] } {
  if (!block || block.kind !== 'table') throw new Error('expected a table')
  return block
}

function cell(rows: TableRow[], row: number, column: number): TableCell {
  const value = rows[row]?.cells[column]
  if (!value) throw new Error(`no cell ${row},${column}`)
  return value
}

describe('parseDocument', () => {
  it('renders a table as cells, not as text', () => {
    const blocks = parseDocument(`До таблицы\n\n${TABLE}\n\nПосле таблицы`)
    expect(blocks.map((block) => block.kind)).toEqual(['paragraph', 'table', 'paragraph'])
    const rows = tableOf(blocks[1]).rows
    expect(rows[0]?.cells.map((item) => item.text)).toEqual(['№ де рева', 'Порода', 'Изъяны'])
    expect(cell(rows, 1, 2).text).toBe('Опасный наклон,\nдупло')
    expect(cell(rows, 2, 0)).toMatchObject({ text: 'ИТОГО', colspan: 2 })
  })

  it('keeps colspan and rowspan', () => {
    const blocks = parseDocument(
      '<table><tr><td rowspan="2">A</td><td>B</td></tr><tr><td>C</td></tr></table>',
    )
    expect(cell(tableOf(blocks[0]).rows, 0, 0)).toMatchObject({ text: 'A', rowspan: 2 })
  })

  it('does not mark a continuation row as a header', () => {
    // A page break can cut a table in half: the first rendered row is data, not captions.
    const blocks = parseDocument(
      '<table><tr><td>6</td><td>53.388793<br/>49.486941</td><td>Клен</td></tr></table>',
    )
    const row = tableOf(blocks[0]).rows[0]
    expect(row?.header).toBe(false)
  })

  it('strips leftover markup but keeps the words', () => {
    const blocks = parseDocument('<p>Приказ <b>№ 912</b></p>')
    expect(blocks).toEqual([{ kind: 'paragraph', text: 'Приказ № 912' }])
  })

  it('decodes entities', () => {
    const blocks = parseDocument('<table><tr><td>А&nbsp;Б &amp; В</td></tr></table>')
    expect(cell(tableOf(blocks[0]).rows, 0, 0).text).toBe('А Б & В')
  })

  it('marks a short colon line as a heading', () => {
    const blocks = parseDocument('Раздел 1:\n\nОбычный текст документа.')
    expect(blocks[0]).toEqual({ kind: 'heading', text: 'Раздел 1:' })
  })

  it('never throws on a broken table', () => {
    expect(() => parseDocument('<table><tr><td>без конца')).not.toThrow()
    expect(parseDocument('<table><tr><td>без конца')).toEqual([
      { kind: 'paragraph', text: 'без конца' },
    ])
  })
})

describe('pageBlocks', () => {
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

  it('reads titles as headings and text as paragraphs', () => {
    const blocks = pageBlocks(
      page([
        block('title', { text: 'Акт обследования' }),
        block('text', { text: 'Лесных насаждений парка.' }),
      ]),
    )
    expect(blocks).toEqual([
      { kind: 'heading', text: 'Акт обследования' },
      { kind: 'paragraph', text: 'Лесных насаждений парка.' },
    ])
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
                    { text: 'Клен', rowspan: 1, colspan: 1, header: false },
                  ],
                },
              ],
            },
          ],
        }),
      ]),
    )
    const rows = tableOf(blocks[0]).rows
    expect(rows).toEqual([
      {
        header: false,
        cells: [
          { text: 'Порода', rowspan: 1, colspan: 1, header: true },
          { text: 'Клен', rowspan: 1, colspan: 1, header: false },
        ],
      },
    ])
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

  it('names the document from its first heading', () => {
    expect(
      firstHeading([
        { kind: 'paragraph', text: 'текст' },
        { kind: 'heading', text: 'Акт № 1' },
      ]),
    ).toBe('Акт № 1')
  })
})

describe('trimOverlap', () => {
  it('drops the shared prefix of the next chunk', () => {
    const first = 'Начало фрагмента. Общая часть, которая повторяется в следующем фрагменте.'
    const second = 'Общая часть, которая повторяется в следующем фрагменте. Продолжение текста.'
    expect(trimOverlap(first, second)).toBe('Продолжение текста.')
  })

  it('keeps text that does not overlap', () => {
    expect(trimOverlap('Один.', 'Два.')).toBe('Два.')
  })

  it('ignores a trivial overlap', () => {
    expect(trimOverlap('...конец', '...начало')).toBe('...начало')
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
    const blocks = parseDocument(`наклон\n\n<table><tr><td>наклон</td></tr></table>`)
    expect(countHits(blocks, 'наклон')).toBe(2)
  })
})
