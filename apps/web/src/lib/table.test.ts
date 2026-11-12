import { describe, expect, it } from 'vitest'

import { spreadGrid, tableGrid, toCsv, toMarkdown, toTsv, cellColumns } from './table'

const SIMPLE = [
  { cells: [{ text: 'Срок' }, { text: 'Сумма' }] },
  { cells: [{ text: '30 дней' }, { text: '100 000' }] },
]

describe('tableGrid', () => {
  it('expands a colspan into an empty slot so later columns stay aligned', () => {
    const grid = tableGrid([
      { cells: [{ text: 'Итого', colspan: 2 }, { text: 'Подпись' }] },
      { cells: [{ text: 'Аренда' }, { text: '1000' }, { text: 'Иванов' }] },
    ])

    expect(grid).toEqual([
      ['Итого', '', 'Подпись'],
      ['Аренда', '1000', 'Иванов'],
    ])
  })

  it('carries a rowspan into the next row instead of shifting a cell left', () => {
    const grid = tableGrid([
      { cells: [{ text: 'Раздел', rowspan: 2 }, { text: 'Сумма' }] },
      { cells: [{ text: '100' }] },
    ])

    expect(grid).toEqual([
      ['Раздел', 'Сумма'],
      ['', '100'],
    ])
  })

  it('resolves a cell that spans both directions', () => {
    const grid = tableGrid([
      { cells: [{ text: 'Блок', colspan: 2, rowspan: 2 }, { text: 'Кто' }] },
      { cells: [{ text: 'Петров' }] },
    ])

    expect(grid).toEqual([
      ['Блок', '', 'Кто'],
      ['', '', 'Петров'],
    ])
  })

  it('treats a broken span as one cell', () => {
    const grid = tableGrid([{ cells: [{ text: 'A', colspan: 0, rowspan: -3 }, { text: 'B' }] }])

    expect(grid).toEqual([['A', 'B']])
  })
})

describe('spreadGrid', () => {
  it('repeats a merged label over every slot the merge covers', () => {
    // The page draws one label over five rows; a file has no merge to hold it, so the label
    // travels with each of them (ADR-0105).
    const grid = spreadGrid([
      { cells: [{ text: 'Раздел 1', rowspan: 2 }, { text: 'Сумма' }] },
      { cells: [{ text: '100' }] },
    ])

    expect(grid).toEqual([
      ['Раздел 1', 'Сумма'],
      ['Раздел 1', '100'],
    ])
  })

  it('repeats a cell that spans both directions', () => {
    const grid = spreadGrid([
      { cells: [{ text: 'Блок', colspan: 2, rowspan: 2 }, { text: 'Кто' }] },
      { cells: [{ text: 'Петров' }] },
    ])

    expect(grid).toEqual([
      ['Блок', 'Блок', 'Кто'],
      ['Блок', 'Блок', 'Петров'],
    ])
  })

  it('stays inside the grid for a span wider than the table', () => {
    expect(spreadGrid([{ cells: [{ text: 'A', colspan: 4, rowspan: 2 }] }])).toEqual([
      ['A', 'A', 'A', 'A'],
      ['A', 'A', 'A', 'A'],
    ])
  })
})

describe('toCsv', () => {
  it('starts with a BOM and separates fields with a semicolon', () => {
    expect(toCsv(SIMPLE)).toBe('\uFEFFСрок;Сумма\r\n30 дней;100 000')
  })

  it('quotes semicolons, quotes and line breaks inside a cell', () => {
    const csv = toCsv([
      { cells: [{ text: 'А;Б' }, { text: 'он сказал "да"' }, { text: 'две\nстроки' }] },
    ])

    expect(csv).toBe('\uFEFF"А;Б";"он сказал ""да""";"две\nстроки"')
  })

  it('returns nothing for an empty table', () => {
    expect(toCsv([])).toBe('')
  })
})

describe('toTsv', () => {
  it('joins cells with a tab and rows with a newline', () => {
    expect(toTsv(SIMPLE)).toBe('Срок\tСумма\n30 дней\t100 000')
  })

  it('keeps tabs and line breaks inside a quoted cell', () => {
    expect(
      toTsv([{ cells: [{ text: 'до\tпосле' }, { text: 'первая\nвторая' }, { text: 'a"b' }] }]),
    ).toBe('"до\tпосле"\t"первая\nвторая"\t"a""b"')
  })

  it('repeats the merged label, so a sorted file keeps its groups', () => {
    expect(toTsv([{ cells: [{ text: 'A', colspan: 2 }, { text: 'B' }] }])).toBe('A\tA\tB')
  })
})

describe('toMarkdown', () => {
  it('writes a header and a separator with one column per grid slot', () => {
    expect(toMarkdown(SIMPLE)).toBe(
      ['| Срок | Сумма |', '| --- | --- |', '| 30 дней | 100 000 |'].join('\n'),
    )
  })

  it('pads a ragged row to the width of the table', () => {
    expect(
      toMarkdown([{ cells: [{ text: 'A' }, { text: 'B' }] }, { cells: [{ text: '1' }] }]),
    ).toBe(['| A | B |', '| --- | --- |', '| 1 |  |'].join('\n'))
  })

  it('repeats a merged label, so the sorted table keeps its groups', () => {
    expect(
      toMarkdown([
        { cells: [{ text: 'Раздел', colspan: 2 }] },
        { cells: [{ text: 'а' }, { text: 'б' }] },
      ]),
    ).toBe(['| Раздел | Раздел |', '| --- | --- |', '| а | б |'].join('\n'))
  })

  it('escapes a pipe and turns a line break into a break marker', () => {
    expect(toMarkdown([{ cells: [{ text: 'А | Б' }, { text: 'раз\nдва' }] }])).toBe(
      '| А \\| Б | раз<br>два |\n| --- | --- |',
    )
  })

  it('returns nothing for an empty table', () => {
    expect(toMarkdown([])).toBe('')
  })
})

describe('a value a spreadsheet can add up', () => {
  it('writes a non-breaking space as the space it looks like', () => {
    // OCR writes "120\u00a0000" as one word: one string to Excel, and the column of sums
    // imports and sorts as text (ADR-0099).
    const rows = [{ cells: [{ text: 'Аренда' }, { text: '120\u00a0000' }] }]

    expect(toCsv(rows)).toContain('Аренда;120 000')
    expect(toTsv(rows)).toContain('Аренда\t120 000')
  })

  it('puts a cell in the column its spans actually give it', () => {
    // A cell's position in the row is not its column: a `colspan` beside it takes the slots
    // between, and a header aligned by counting cells lands under the wrong heading.
    const rows = [
      { cells: [{ text: 'Итого', colspan: 2 }, { text: '5' }] },
      { cells: [{ text: 'а' }, { text: 'б' }, { text: 'в' }] },
    ]

    expect(cellColumns(rows)).toEqual([
      [0, 2],
      [0, 1, 2],
    ])
  })
})
