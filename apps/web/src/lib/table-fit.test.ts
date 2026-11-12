import { describe, expect, it } from 'vitest'

import type { TableRow } from './page-table'
import { cellColumns, tableSize } from './table'
import { columnAligns, columnKinds, NARROW } from './table-fit'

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
