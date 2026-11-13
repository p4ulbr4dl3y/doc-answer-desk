import { describe, expect, it } from 'vitest'

import type { TableRow } from './page-table'
import { escapeCell, tableMarkup, withTable } from './table-markup'

function row(texts: readonly string[], header = false): TableRow {
  return {
    header,
    cells: texts.map((text) => ({ text, colspan: 1, rowspan: 1, header })),
  }
}

describe('tableMarkup', () => {
  it('writes the shape the server parses, span for span', () => {
    // `PageView.to_page` rebuilds a block's tables by parsing its text and never trusts the
    // tables a client sends, so this string is the only thing that carries a correction in.
    const rows: TableRow[] = [row(['Наименование', 'Сумма'], true), row(['Аренда', '120 000'])]

    expect(tableMarkup(rows)).toBe(
      '<table><tr><th>Наименование</th><th>Сумма</th></tr>' +
        '<tr><td>Аренда</td><td>120 000</td></tr></table>',
    )
  })

  it('declares a merge, and says nothing about a cell that covers one slot', () => {
    const rows: TableRow[] = [
      { header: false, cells: [{ text: 'Блок', colspan: 2, rowspan: 1, header: false }] },
      {
        header: false,
        cells: [
          { text: 'а', colspan: 1, rowspan: 3, header: false },
          { text: 'б', colspan: 1, rowspan: 1, header: false },
        ],
      },
    ]

    expect(tableMarkup(rows)).toBe(
      '<table><tr><td colspan="2">Блок</td></tr>' +
        '<tr><td rowspan="3">а</td><td>б</td></tr></table>',
    )
  })

  it('writes the document’s own characters, not the markup’s', () => {
    // A cell holding "Аренда < 5%" must come back as that, not as a broken element.
    expect(escapeCell('Аренда < 5% & выше')).toBe('Аренда &lt; 5% &amp; выше')
    expect(escapeCell('первая\nвторая')).toBe('первая<br/>вторая')
  })

  it('writes an empty table as no table at all, which is what it is', () => {
    expect(tableMarkup([])).toBe('<table></table>')
  })
})

describe('withTable', () => {
  it('replaces the table the block already had', () => {
    const text = '<p>Итого за год</p><table><tr><td>старое</td></tr></table>'

    expect(withTable(text, '<table><tr><td>новое</td></tr></table>')).toBe(
      '<p>Итого за год</p><table><tr><td>новое</td></tr></table>',
    )
  })

  it('leaves a second table of the block alone', () => {
    const text = '<table><tr><td>раз</td></tr></table><table><tr><td>два</td></tr></table>'

    expect(withTable(text, '<table><tr><td>новое</td></tr></table>')).toBe(
      '<table><tr><td>новое</td></tr></table><table><tr><td>два</td></tr></table>',
    )
  })

  it('adds the table to a block that had none', () => {
    expect(withTable('Просто строка', '<table><tr><td>1</td></tr></table>')).toBe(
      'Просто строка\n<table><tr><td>1</td></tr></table>',
    )
    expect(withTable('   ', '<table><tr><td>1</td></tr></table>')).toBe(
      '<table><tr><td>1</td></tr></table>',
    )
  })
})
