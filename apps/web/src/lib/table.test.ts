import { describe, expect, it } from 'vitest'

import {
  calculateTotals,
  formatTotal,
  parseNumericValue,
  tableGrid,
  toCsv,
  toJson,
  toMarkdown,
  toTsv,
} from './table'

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

  it('uses the expanded grid, not the raw span list', () => {
    expect(toTsv([{ cells: [{ text: 'A', colspan: 2 }, { text: 'B' }] }])).toBe('A\t\tB')
  })
})

describe('toMarkdown', () => {
  it('writes a header and a separator with one column per grid slot', () => {
    expect(toMarkdown(SIMPLE)).toBe(
      ['| Срок | Сумма |', '| --- | --- |', '| 30 дней | 100 000 |'].join('\n'),
    )
  })

  it('pads a ragged row to the width of the table', () => {
    expect(toMarkdown([{ cells: [{ text: 'A', colspan: 2 }] }])).toBe('| A |  |\n| --- | --- |')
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

describe('toJson', () => {
  it('converts table with header to array of objects', () => {
    const json = JSON.parse(toJson(SIMPLE, true))
    expect(json).toEqual([{ Срок: '30 дней', Сумма: '100 000' }])
  })

  it('converts headless table to 2D array', () => {
    const json = JSON.parse(toJson(SIMPLE, false))
    expect(json).toEqual([
      ['Срок', 'Сумма'],
      ['30 дней', '100 000'],
    ])
  })
})

describe('parseNumericValue', () => {
  it('handles spaces, commas and currency symbols', () => {
    expect(parseNumericValue(' 100 000,50 ₽ ')).toBe(100000.5)
    expect(parseNumericValue('−15,2%')).toBe(-15.2)
    expect(parseNumericValue('(500)')).toBe(-500)
    expect(parseNumericValue('не число')).toBeNull()
  })
})

describe('calculateTotals and formatTotal', () => {
  it('sums numeric columns and skips non-numeric ones', () => {
    const grid = [
      ['Услуга', 'Сумма', 'Кол-во'],
      ['Аренда', '100,50', '2'],
      ['Связь', '200,50', '3'],
    ]
    const totals = calculateTotals(grid, true)
    expect(totals[0]).toBeNull()
    expect(totals[1]?.sum).toBe(301)
    expect(totals[1]?.count).toBe(2)
    expect(totals[2]?.sum).toBe(5)
    expect(totals[1]?.hasDecimals).toBe(true)

    expect(formatTotal(totals[1]!.sum, true).replace(/\s/g, ' ')).toMatch(/301[,.]00/)
  })
})

