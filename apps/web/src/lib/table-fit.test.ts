import { describe, expect, it } from 'vitest'

import type { TableRow } from './page-table'
import { cellColumns, tableSize } from './table'
import { columnAligns, columnKinds, NARROW, slackColumn } from './table-fit'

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
