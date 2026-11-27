import { describe, expect, it } from 'vitest'

import type { Page } from '@/api/types'
import type { Block, TableCell, TableRow } from './document'
import {
  blockHead,
  blockIds,
  blockReads,
  highlight,
  pageBlocks,
  sectionBreak,
  stripLeadingTitle,
  withoutLeadingTitle,
} from './document'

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

function block(
  type: string,
  overrides: Partial<Page['blocks'][number]> = {},
): Page['blocks'][number] {
  const kind =
    type === 'title'
      ? 'heading'
      : type === 'table'
        ? 'table'
        : type === 'footnote' || type === 'figure'
          ? 'note'
          : type === 'header' || type === 'footer' || type === 'page_number'
            ? 'decoration'
            : 'paragraph'
  return {
    block_id: `${type}-1`,
    kind,
    tight: false,
    type,
    text: '',
    text_plain: '',
    bbox: null,
    tables: [],
    ...overrides,
  }
}

function table(
  rows: { cells: { text: string; rowspan: number; colspan: number; header: boolean }[] }[],
): Page['blocks'][number]['tables'][number] {
  return {
    has_header: false,
    column_aligns: [],
    column_kinds: [],
    total_rows: [],
    slack_column: null,
    rows: rows.map((line) => ({
      cells: line.cells.map((cell) => ({ ...cell, numeric: false })),
    })),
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

  it('keeps consecutive lines on one line pitch, and paragraphs apart', () => {
    // Real geometry from a signature block: three lines 49px apart on a 2338px page, then
    // a blank line before the next paragraph.
    const blocks = pageBlocks(
      page([
        block('text', { text: 'Директор Департамента', bbox: [976, 293, 1327, 330] }),
        block('text', { text: 'государственной политики и', bbox: [974, 342, 1394, 379] }),
        block('text', { text: 'ООПТ Минприроды России', bbox: [978, 442, 1382, 476] }),
      ]),
    )
    expect(blocks.map((item) => item.tight ?? false)).toEqual([false, true, false])
  })

  it('joins nothing when the page has no geometry', () => {
    const blocks = pageBlocks(
      page([block('text', { text: 'первая строка' }), block('text', { text: 'вторая строка' })]),
    )
    expect(blocks.every((item) => item.tight === undefined)).toBe(true)
  })

  it('measures a heading it can measure and says nothing about the rest', () => {
    // A title set large on the page, and one the engine never measured: a section break is
    // a fact about the page, and a page that was not measured has no fact to give.
    const blocks = pageBlocks(
      page([
        block('title', { text: 'РАЗДЕЛ ПЕРВЫЙ', bbox: [700, 1588, 900, 1690] }),
        block('title', { text: 'Статья 82', bbox: [700, 1700, 900, 1740] }),
        block('title', { text: 'Без рамки' }),
      ]),
    )
    const [section, article, unknown] = blocks
    expect(section?.size).toBeCloseTo(102 / 2338, 6)
    expect(article?.size).toBeCloseTo(40 / 2338, 6)
    expect(unknown && 'size' in unknown).toBe(false)
  })

  it('reads the type size, not the box, of a heading that wrapped', () => {
    // The page breaks a long heading into two lines itself; the box is twice as tall and
    // says nothing about how big the type is.
    const blocks = pageBlocks(
      page([block('title', { text: 'ФЕДЕРАТИВНОЕ\nУСТРОЙСТВО', bbox: [700, 100, 900, 180] })]),
    )
    expect(blocks[0]?.size).toBeCloseTo(40 / 2338, 6)
  })

  it('drops the markdown marker a heading arrives with', () => {
    const blocks = pageBlocks(
      page([block('title', { text: 'Обращение к акционерам\n## Председателя Совета' })]),
    )
    expect(blocks).toEqual([
      { kind: 'heading', text: 'Обращение к акционерам\nПредседателя Совета', id: 'title-1' },
    ])
  })

  it('prints the plain text the server sent, not the markup', () => {
    // `text` stays the stored markup because the editor saves it back; `text_plain` is the
    // block as a reader reads it, and the client does not strip tags of its own.
    const blocks = pageBlocks(
      page([
        block('text', {
          text: 'Учреждения <MERGE> края',
          text_plain: 'Учреждения  края',
        }),
      ]),
    )
    expect(blocks).toEqual([{ kind: 'paragraph', text: 'Учреждения  края', id: 'text-1' }])
  })

  it('falls back to the markup of a page recorded before the field existed', () => {
    const blocks = pageBlocks(
      page([block('text', { text: 'Учреждения <MERGE> края', text_plain: '' })]),
    )
    // The fallback removes the tag and leaves the gap it stood in: two spaces, not three.
    expect(blocks).toEqual([{ kind: 'paragraph', text: 'Учреждения   края', id: 'text-1' }])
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

  it('preserves non-empty figure alt-text and fenced code blocks', () => {
    const blocks = pageBlocks(
      page([
        block('figure', { text: 'Схема узла учёта' }),
        block('text', { text: '```python\ndef add(a, b):\n    return a + b\n```' }),
      ]),
    )
    expect(blocks).toEqual([
      { kind: 'note', text: 'Схема узла учёта', id: 'figure-1' },
      { kind: 'code', text: 'def add(a, b):\n    return a + b', id: 'text-1' },
    ])
  })

  it('keeps a footnote as a note rather than a paragraph of the page', () => {
    // The reader tells a remark from the article it annotates; the length decides only
    // whether it is printed or offered (see NOTE_CHARS).
    const blocks = pageBlocks(
      page([
        block('text', { text: 'Статья 128' }),
        block('footnote', { text: '²⁹ Редакция статьи приведена в соответствии с Законом' }),
      ]),
    )
    expect(blocks.map((b) => b.kind)).toEqual(['paragraph', 'note'])
  })

  it('does not join a note to the line above it', () => {
    // A note starts at the bottom of the page, not under the paragraph it refers to.
    const blocks = pageBlocks(
      page([
        block('text', { text: 'Первая строка', bbox: [0, 0, 100, 10] }),
        block('footnote', { text: 'Сноска', bbox: [0, 12, 100, 20] }),
      ]),
    )
    expect(blocks[1]?.tight).toBeUndefined()
  })

  it('renders structured tables, not the raw markup the block also carries', () => {
    const blocks = pageBlocks(
      page([
        block('table', {
          text: '<table><tr><td>A</td></tr></table>',
          tables: [
            table([
              {
                cells: [
                  { text: 'Порода', rowspan: 1, colspan: 1, header: true },
                  { text: 'Клен', rowspan: 1, colspan: 2, header: false },
                ],
              },
            ]),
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
          { text: 'Порода', rowspan: 1, colspan: 1, header: true, numeric: false },
          { text: 'Клен', rowspan: 1, colspan: 2, header: false, numeric: false },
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
            table([
              {
                cells: [
                  { text: 'Порода', rowspan: 1, colspan: 1, header: true },
                  { text: 'Изъяны', rowspan: 1, colspan: 1, header: true },
                ],
              },
            ]),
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
          tables: [table([{ cells: [{ text: '', rowspan: 1, colspan: 2, header: true }] }])],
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

  it('marks every word of a phrase, not the phrase itself', () => {
    // "сроки оплаты" appears with the words apart; the reader is looking for both.
    expect(highlight('Срок действия и оплата услуг', 'сроки оплаты')).toEqual([
      { text: 'Срок', hit: true },
      { text: ' действия и ', hit: false },
      // The stem is grown back to the whole word, so the mark is never a fragment.
      { text: 'оплата', hit: true },
      { text: ' услуг', hit: false },
    ])
  })

  it('reads punctuation in the query as a separator, not as a word', () => {
    expect(highlight('цена (руб.) 300', '(руб.)')).toEqual([
      { text: 'цена (', hit: false },
      { text: 'руб', hit: true },
      { text: '.) 300', hit: false },
    ])
  })
})

describe('short words', () => {
  it('does not mark an acronym inside a longer word', () => {
    const segments = highlight('Конденсат и НДС в отчёте', 'НДС')
    expect(segments.filter((part) => part.hit).map((part) => part.text)).toEqual(['НДС'])
  })

  it('marks an acronym where it is a word of its own', () => {
    const segments = highlight('Ставка НДС 20 %', 'ндс')
    expect(segments.filter((part) => part.hit).map((part) => part.text)).toEqual(['НДС'])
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

  it('keeps a title the next line continues', () => {
    // OCR reads "ОБЗОР" as a heading and the rest of the title as a paragraph: dropping
    // the first word leaves the page starting mid-phrase, in lower case.
    const blocks: Block[] = [
      { kind: 'heading', text: 'ОБЗОР' },
      { kind: 'paragraph', text: 'правовых позиций, отраженных в судебных актах' },
    ]
    expect(withoutLeadingTitle(blocks, 'ОБЗОР')).toEqual(blocks)
  })

  it('still drops a title the next line does not continue', () => {
    const blocks: Block[] = [
      { kind: 'heading', text: 'Памятка' },
      { kind: 'paragraph', text: 'Приветствуем.' },
    ]
    expect(withoutLeadingTitle(blocks, 'Памятка')).toEqual([
      { kind: 'paragraph', text: 'Приветствуем.' },
    ])
  })
})

describe('stripLeadingTitle', () => {
  const blocks = (texts: ['heading' | 'paragraph', string][]): Block[] =>
    texts.map(([kind, text]) => ({ kind, text }))

  it('drops the copy on the first page that has it, not on page one', () => {
    // A cover read as headers and a figure leaves the real title on the next page.
    const pages = [
      { page: 0, blocks: blocks([['paragraph', 'Обложка']]) },
      {
        page: 1,
        blocks: blocks([
          ['heading', 'Памятка'],
          ['paragraph', 'Текст'],
        ]),
      },
    ]
    expect(stripLeadingTitle(pages, 'Памятка')).toEqual([
      { page: 0, blocks: [{ kind: 'paragraph', text: 'Обложка' }] },
      { page: 1, blocks: [{ kind: 'paragraph', text: 'Текст' }] },
    ])
  })

  it('leaves a page whose first heading is its own', () => {
    const pages = [
      {
        page: 0,
        blocks: blocks([
          ['heading', 'Раздел 1'],
          ['paragraph', 'Текст'],
        ]),
      },
      { page: 1, blocks: blocks([['heading', 'Раздел 2']]) },
    ]
    expect(stripLeadingTitle(pages, 'Памятка')).toEqual(pages)
  })

  it('returns a copy, never the array it was given', () => {
    const pages = [{ page: 0, blocks: blocks([['paragraph', 'Текст']]) }]
    expect(stripLeadingTitle(pages, '')).not.toBe(pages)
  })
})

describe('sectionBreak', () => {
  // The page's own measurements: articles set at 33–42px on a 2338px sheet, sections at 87–96.
  const articles = Array.from({ length: 20 }, () => 35 / 2338)
  const sections = [90 / 2338, 96 / 2338]

  it('draws the level the page drew, and nothing above it', () => {
    const threshold = sectionBreak([...articles, ...sections])
    expect(threshold).toBeGreaterThan(35 / 2338)
    expect(threshold).toBeLessThan(90 / 2338)
  })

  it('leaves a flat list flat', () => {
    expect(sectionBreak(articles)).toBe(0)
  })

  it('does not call two headings a distribution', () => {
    expect(sectionBreak([35 / 2338, 96 / 2338])).toBe(0)
  })

  it('says nothing when nothing was measured', () => {
    expect(sectionBreak([0, 0, 0, 0, 0, 0, 0, 0])).toBe(0)
    expect(sectionBreak([])).toBe(0)
  })
})

describe('blockReads', () => {
  it('prints the plain twin the server sent, not the stored markup', () => {
    // The scan hover and the editor's caption showed `<table><tr><td>` for a table block:
    // the one place in the product where markup reached the screen (ADR-0098).
    expect(
      blockReads({
        text: '<table><tr><td>Аренда</td><td>120 000</td></tr></table>',
        text_plain: 'Аренда\u00a0·\u00a0120 000',
      }),
    ).toBe('Аренда\u00a0·\u00a0120 000')
  })

  it('falls back to the markup when a server sent no plain twin', () => {
    expect(blockReads({ text: 'Аренда', text_plain: '' })).toBe('Аренда')
    expect(blockReads({ text: 'Аренда' })).toBe('Аренда')
  })
})

describe('blockHead', () => {
  const mkTable = (rows: string[][]) =>
    table(
      rows.map((texts) => ({
        cells: texts.map((text) => ({ text, colspan: 1, rowspan: 1, header: false })),
      })),
    )

  it('says a table names its columns when the row above them holds words and they hold values', () => {
    expect(
      blockHead({
        type: 'table',
        tables: [
          mkTable([
            ['Продукт', 'Сумма'],
            ['Сыр', '228'],
          ]),
        ],
      }),
    ).toBe(true)
  })

  it('says nothing for a block that is not a table, or for a table of words', () => {
    // A paragraph has no columns to name, and a table of names has no values under them: the
    // first row of both is a row (ADR-0104).
    expect(blockHead({ type: 'text' })).toBe(false)
    expect(blockHead({ type: 'table', tables: [] })).toBe(false)
    expect(blockHead({ type: 'table', tables: [mkTable([['Сотрудник'], ['Смирнов']])] })).toBe(
      false,
    )
  })
})

describe('blockIds', () => {
  it('keeps the first id a citation names and makes every later copy its own', () => {
    // One block holds two tables; both used to draw under `block-7`, and a citation that
    // named block 7 scrolled to the first table whatever the second one said.
    const ids = blockIds([
      { kind: 'table', rows: [], id: 'b7' },
      { kind: 'table', rows: [], id: 'b7' },
      { kind: 'paragraph', text: 'дальше', id: 'b8' },
    ])

    expect(ids).toEqual(['b7', 'b7-2', 'b8'])
  })

  it('leaves a block without an id without one', () => {
    expect(blockIds([{ kind: 'paragraph', text: 'x' }])).toEqual([''])
  })
})
