import { describe, expect, it } from 'vitest'

import type { TableRow } from './page-table'
import { cellColumns, tableSize } from './table'
import {
  columnAligns,
  columnKinds,
  FLOW_MAX,
  NARROW,
  overflows,
  pairName,
  previewColumns,
  previewPairs,
  previewTemplate,
  slackColumn,
} from './table-fit'

/** A row of plain cells: the only thing these rules read is the text and the spans. */
function row(texts: readonly string[], header = false): TableRow {
  return {
    header,
    cells: texts.map((text) => ({ text, colspan: 1, rowspan: 1, header })),
  }
}

function fit(rows: readonly TableRow[]) {
  const starts = cellColumns(rows)
  const width = tableSize(rows).width
  return { kinds: columnKinds(rows, starts, width), aligns: columnAligns(rows, starts, width) }
}

describe('columnKinds', () => {
  it('hugs a column of numbers, dates and short labels', () => {
    const { kinds } = fit([row(['№', 'Дата', 'Сумма'], true), row(['1', '01.01.2025', '120 000'])])
    expect(kinds).toEqual(['hug', 'hug', 'hug'])
  })

  it('lets a column of prose flow', () => {
    const { kinds } = fit([
      row(['№', 'Номенклатура'], true),
      row(['1', 'Аренда нежилого помещения в центре города']),
    ])
    expect(kinds).toEqual(['hug', 'flow'])
  })

  it('measures the heading with the column: a heading is what the column holds', () => {
    const { kinds } = fit([row(['Стоимость 1 кг'], true), row(['120'])])
    expect(kinds).toEqual(['hug'])
    expect('Стоимость 1 кг'.length).toBeLessThanOrEqual(NARROW)
  })

  it('counts an empty cell for nothing', () => {
    const { kinds } = fit([row(['Итого'], true), row(['']), row(['482'])])
    expect(kinds).toEqual(['hug'])
  })

  it('sizes the columns under a merged heading by what stands in them', () => {
    // "Показатель за 2025 год" spans two columns and says nothing about how wide either one
    // should be: counting it would widen the first of them.
    const merged: TableRow = {
      header: true,
      cells: [
        { text: '', colspan: 1, rowspan: 1, header: true },
        { text: 'Показатель за 2025 год', colspan: 2, rowspan: 1, header: true },
      ],
    }
    const { kinds } = fit([merged, row(['Аренда', '12', '14'])])
    expect(kinds).toHaveLength(3)
    expect(kinds[0]).toBe('hug')
    expect(kinds[1]).toBe('hug')
  })
})

describe('columnAligns', () => {
  it('stands a heading over its own digits', () => {
    const { aligns } = fit([
      row(['Наименование', 'Стоимость 1 кг'], true),
      row(['Аренда', '120 000']),
      row(['Охрана', '45 700,50 ₽']),
    ])
    expect(aligns).toEqual(['left', 'right'])
  })

  it('counts a dash as a missing number, not as a word', () => {
    // `—` and `н/д` are numbers the document does not have, not prose: they stay in the
    // column's digits, and they do not move its heading.
    const { aligns } = fit([row(['Сумма'], true), row(['120']), row(['н/д']), row(['—'])])
    expect(aligns).toEqual(['right'])
  })

  it('moves a column left when a real word stands among the digits', () => {
    const { aligns } = fit([row(['Сумма'], true), row(['120']), row(['не указано'])])
    expect(aligns).toEqual(['left'])
  })

  it('lets nobody vote for a column that has no values', () => {
    const { aligns } = fit([row(['Продукт', 'Комментарий'], true), row(['Аренда', ''])])
    expect(aligns).toEqual(['left', 'left'])
  })

  it('reads an unflagged row of labels as the heading, not as a value', () => {
    // OCR writes `<td>` for the label row too: with "Стоимость 1 кг" counted as a value, its
    // own column of numbers stood left while the numbers stood right (ADR-0104).
    const { aligns } = fit([
      row(['№', 'Продукт', 'Стоимость 1 кг']),
      row(['1', 'Сыр', '228']),
      row(['2', 'Яблоки', '43']),
    ])
    expect(aligns).toEqual(['right', 'left', 'right'])
  })

  it('lets a row of итог summarize without voting', () => {
    // The document prints "Итого:" in the column that fits, not in the column of the number
    // it adds up: the label must not turn "Количество кг" into a column of words.
    const { aligns } = fit([
      row(['Количество кг', 'Всего руб.'], true),
      row(['1', '228']),
      row(['Итого:', '482']),
    ])
    expect(aligns).toEqual(['right', 'right'])
  })

  it('counts a heading and a merged cell for no column', () => {
    // `100` under a spanning heading: neither the heading nor the merge decides an edge.
    const spanning: TableRow = {
      header: false,
      cells: [{ text: '100', colspan: 2, rowspan: 1, header: false }],
    }
    const { aligns } = fit([row(['Итого', 'Сумма'], true), spanning])
    expect(aligns).toEqual(['left', 'left'])
  })
})

describe('slackColumn, the column the surplus belongs to', () => {
  const slack = (rows: readonly TableRow[]) =>
    slackColumn(rows, cellColumns(rows), tableSize(rows).width)

  it('gives the room the table does not need to the column that says words', () => {
    // The table fills the text it stands in, and a column of digits cannot use a wider box:
    // the surplus belongs to the column of names (ADR-0104).
    expect(
      slack([
        row(['№', 'Продукт', 'Стоимость 1 кг', 'Количество кг', 'Всего руб.']),
        row(['1', 'Сыр', '228', '1', '228']),
        row(['2', 'Яблоки', '43', '2', '86']),
        row(['', '', '', 'Итого:', '482']),
      ]),
    ).toBe(1)
  })

  it('counts cells, not letters: a heading over four numbers is not the column to widen', () => {
    // "Стоимость 1 кг" is the longest text in the table and the wrong answer: it is one word
    // over four values, while "Продукт" is four words.
    expect(
      slack([row(['Продукт', 'Стоимость 1 кг']), row(['Сыр', '228']), row(['Яблоки', '43'])]),
    ).toBe(0)
  })

  it('names nobody when the table is a grid of numbers', () => {
    // There is no column the extra width would tell the reader anything in: the surplus is
    // spread, which is as good as it gets for a grid of digits.
    expect(slack([row(['1', '228']), row(['2', '43'])])).toBeNull()
  })

  it('prefers the longer of two columns that say as many words', () => {
    expect(slack([row(['Комментарий', 'Кто']), row(['Смирнов', 'Петров'])])).toBe(0)
  })
})

describe('previewColumns, the layout of a preview', () => {
  const preview = (rows: readonly TableRow[]) =>
    previewColumns(rows, cellColumns(rows), tableSize(rows).width)

  it('gives a column of digits its own narrow width and a column of words the room left', () => {
    // D8: `repeat(N, 1fr)` divided the box evenly, so the `№` of one digit took as much room
    // as the name of the product and eight columns drew every cell over its neighbour.
    const columns = preview([
      row(['№', 'Номенклатура', 'Стоимость 1 кг'], true),
      row(['1', 'Аренда нежилого помещения в центре', '120 000']),
    ])

    expect(columns[0]).toEqual({ kind: 'hug', width: 'min-content' })
    expect(columns[1]?.kind).toBe('flow')
    // The column of words takes the room the box has left, between the narrowest it can be
    // and the widest a column of words is readable at.
    expect(columns[1]?.width).toContain('1fr')
    expect(columns[1]?.width.startsWith('minmax(min-content')).toBe(true)
    expect(columns[2]).toEqual({ kind: 'hug', width: 'min-content' })
  })

  it('never lets a number wrap and never lets a word break inside the box', () => {
    const template = previewTemplate(preview([row(['Сумма']), row(['40 608']), row(['1 200'])]))
    // A hugging column stands at `min-content`, which for a number is the whole value: the
    // grid cannot cut it, and the box scrolls instead.
    expect(template).toBe('min-content')
  })

  it('caps a rising column that is not the slack column, and leaves the slack one fractional', () => {
    // ADR-0118: only the words column may rise, and a column that rises without being the
    // one the surplus is handed to is capped — medium values asking for their full width
    // pushed the eight-column смета past the box. The cap is one constant, not a number
    // spelled per column.
    const rows = [
      // Both columns here are longer than `NARROW`, so both rise. The slack column is the
      // one holding the longest text, so the comment column is slack and the date column
      // rises on its own — and takes the cap, not the surplus.
      row(['Комментарий к строке документа', 'Когда именно'], true),
      row(['Строка один', 'Понедельник утром']),
      row(['Строка два', 'Вторник вечером']),
      row(['Строка три', 'Среда после обеда']),
    ]

    const template = previewTemplate(preview(rows))

    expect(template).toContain(FLOW_MAX)
    expect(template).toContain('minmax(min-content, 1fr)')
  })

  it('lays fourteen columns in fourteen measured tracks, none of them fractions', () => {
    const wide = [
      row(
        Array.from({ length: 14 }, (_, index) => `К${index + 1}`),
        true,
      ),
      row(Array.from({ length: 14 }, (_, index) => `${index + 1}`)),
    ]

    const template = previewTemplate(preview(wide))

    expect(template.split(' ')).toHaveLength(14)
    expect(template).not.toContain('1fr ')
  })
})

describe('overflows', () => {
  it('reports a box whose content runs past its right edge', () => {
    expect(overflows({ scrollWidth: 720, clientWidth: 554 })).toBe(true)
  })

  it('reports nothing for a table that fits exactly', () => {
    // The eight-column смета measured 554 in a box of 554: it fits, and a shade over it
    // would promise a continuation that is not there.
    expect(overflows({ scrollWidth: 554, clientWidth: 554 })).toBe(false)
  })

  it('does not call one rounded pixel an overflow', () => {
    // A fractional device pixel ratio rounds the two numbers differently.
    expect(overflows({ scrollWidth: 555, clientWidth: 554 })).toBe(false)
    expect(overflows({ scrollWidth: 556, clientWidth: 554 })).toBe(true)
  })
})

describe('previewPairs', () => {
  const headed = [
    row(['Период', 'Сумма, руб.', 'Срок оплаты', 'Пеня, руб.'], true),
    row(['Январь 2026', '96 400', '05.02.2026', '0']),
  ]

  it('names a value by its column heading', () => {
    const starts = cellColumns(headed)
    const [record] = previewPairs(headed, 0, starts, tableSize(headed).width)
    expect(record?.map((pair) => pair.name)).toEqual([
      'Период',
      'Сумма, руб.',
      'Срок оплаты',
      'Пеня, руб.',
    ])
    expect(record?.map((pair) => pair.value)).toEqual(['Январь 2026', '96 400', '05.02.2026', '0'])
  })

  it('draws the heading as names, not as a record of its own', () => {
    const starts = cellColumns(headed)
    const records = previewPairs(headed, 0, starts, tableSize(headed).width)
    expect(records).toHaveLength(1)
    expect(records[0]?.some((pair) => pair.value === 'Период')).toBe(false)
  })

  it('numbers a column that has no heading instead of leaving the name blank', () => {
    // A value without a name is the defect ADR-0118 exists to stop; `Колонка 2` is honest.
    const bare = [row(['Сыр', '228']), row(['Молоко', '96'])]
    const starts = cellColumns(bare)
    const records = previewPairs(bare, -1, starts, tableSize(bare).width)
    expect(records[0]?.map((pair) => pair.name)).toEqual(['Колонка 1', 'Колонка 2'])
    expect(records).toHaveLength(2)
  })

  it('marks a value so the pair aligns like the grid does, dates included', () => {
    // A date is a value, not prose: the grid right-aligns it and the pair must not disagree
    // with the grid about the same table.
    const starts = cellColumns(headed)
    const [record] = previewPairs(headed, 0, starts, tableSize(headed).width)
    expect(record?.map((pair) => pair.numeric)).toEqual([false, true, true, true])
  })

  it('names a merged cell once by the first column it covers', () => {
    // A span is one value; repeating it for every covered column would invent values.
    // The cell really spans two columns here: the previous version of this test had two
    // separate `colspan: 1` cells, one of them empty, and was named after a merge it did
    // not contain.
    const merged = [
      row(['Статья', 'Сумма'], true),
      {
        header: false,
        cells: [{ text: '96 400 на всё', colspan: 2, rowspan: 1, header: false }],
      },
    ]
    const starts = cellColumns(merged)
    const [record] = previewPairs(merged, 0, starts, tableSize(merged).width)
    expect(record?.map((pair) => pair.name)).toEqual(['Статья'])
  })

  it('leaves an empty cell out of the record', () => {
    // A blank field in a paper estimate means "nothing was counted here". Drawing it as
    // `Цена —` spends a line of a phone screen on the absence of a value.
    const sparse = [
      row(['№', 'Работа', 'Ед.', 'Кол-во', 'Цена', 'Сумма', 'НДС', 'Итого'], true),
      row(['2', 'Устройство стяжки', 'м²', '128', '', '', '', '']),
    ]
    const starts = cellColumns(sparse)
    const [record] = previewPairs(sparse, 0, starts, tableSize(sparse).width)
    expect(record?.map((pair) => pair.name)).toEqual(['№', 'Работа', 'Ед.', 'Кол-во'])
    expect(record?.some((pair) => pair.value.trim() === '')).toBe(false)
  })

  it('puts the two filled columns of a total before the reader, not six blanks', () => {
    const sparse = [
      row(['№', 'Работа', 'Ед.', 'Кол-во', 'Цена', 'Сумма', 'НДС', 'Итого'], true),
      row(['', '', '', '', '', '518 500', '', '622 200']),
    ]
    const starts = cellColumns(sparse)
    const [record] = previewPairs(sparse, 0, starts, tableSize(sparse).width)
    expect(record?.map((pair) => `${pair.name}=${pair.value}`)).toEqual([
      'Сумма=518 500',
      'Итого=622 200',
    ])
  })

  it('skips a row that has nothing in it at all', () => {
    // Not a record: `windowRows` already drops these from the slice, and a caller that hands
    // the raw export straight in gets the same answer.
    const rows = [row(['Статья', 'Сумма'], true), row(['', '']), row(['Сыр', '228'])]
    const starts = cellColumns(rows)
    const records = previewPairs(rows, 0, starts, tableSize(rows).width)
    expect(records).toHaveLength(1)
    expect(records[0]?.map((pair) => pair.value)).toEqual(['Сыр', '228'])
  })
})

describe('pairName', () => {
  it('keeps a heading that the document has', () => {
    expect(pairName('  Сумма, руб. ', 1)).toBe('Сумма, руб.')
  })

  it('numbers a column whose heading is empty', () => {
    expect(pairName('', 0)).toBe('Колонка 1')
    expect(pairName('   ', 2)).toBe('Колонка 3')
  })
})
