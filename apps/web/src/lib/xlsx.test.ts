import { describe, expect, it } from 'vitest'

import type { TableRow } from './document'
import { digitsOf } from './number'
import { sheetName, toXlsx } from './xlsx'

/** The bytes of every file in the archive, read back the way an unzip tool reads them. */
function unzip(data: Uint8Array): Map<string, string> {
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength)
  const files = new Map<string, string>()
  let at = 0
  while (view.getUint32(at, true) === 0x04034b50) {
    const method = view.getUint16(at + 8, true)
    const size = view.getUint32(at + 18, true)
    const nameLength = view.getUint16(at + 26, true)
    const extraLength = view.getUint16(at + 28, true)
    const name = new TextDecoder().decode(data.subarray(at + 30, at + 30 + nameLength))
    const start = at + 30 + nameLength + extraLength
    const body = data.subarray(start, start + size)
    // Stored entries arrive as they are; a deflated one would have to be inflated, which is
    // exactly what the writer promises not to do.
    expect(method).toBe(0)
    files.set(name, new TextDecoder().decode(body))
    at = start + size
  }
  return files
}

const ROWS: TableRow[] = [
  {
    header: true,
    cells: [
      { text: 'Показатель', colspan: 2, rowspan: 1, header: true },
      { text: '2025', colspan: 1, rowspan: 1, header: true },
    ],
  },
  {
    header: false,
    cells: [
      { text: 'Выручка', colspan: 1, rowspan: 1, header: false },
      { text: '120 000 руб.', colspan: 1, rowspan: 1, header: false },
      { text: '45 700,50 ₽', colspan: 1, rowspan: 1, header: false },
    ],
  },
  {
    header: false,
    cells: [
      { text: 'Убыток', colspan: 1, rowspan: 1, header: false },
      { text: '(12 000)', colspan: 1, rowspan: 1, header: false },
      { text: '—', colspan: 1, rowspan: 1, header: false },
    ],
  },
]

function sheet(rows: TableRow[] = ROWS, header = true): string {
  return unzip(toXlsx(rows, { header })).get('xl/worksheets/sheet1.xml') ?? ''
}

describe('an .xlsx a spreadsheet can read', () => {
  it('is a zip with the parts a workbook needs', () => {
    const files = unzip(toXlsx(ROWS, { header: true }))

    expect([...files.keys()].sort()).toEqual([
      '[Content_Types].xml',
      '_rels/.rels',
      'xl/_rels/workbook.xml.rels',
      'xl/styles.xml',
      'xl/workbook.xml',
      'xl/worksheets/sheet1.xml',
    ])
    expect(files.get('xl/workbook.xml')).toContain('Таблица')
  })

  it('writes a number as a number, with the value the document printed', () => {
    const xml = sheet()

    // No `t` attribute is what makes a cell a number: with `t="str"` Excel keeps the text.
    expect(xml).toContain('<c r="B2" s="4"><v>120000</v></c>')
    expect(xml).toContain('<c r="B3" s="4"><v>-12000</v></c>')
    // Kopecks arrive as 0,50, not as a rounded 45 701.
    expect(xml).toContain('<c r="C2" s="3"><v>45700.5</v></c>')
    expect(digitsOf('45 700,50 ₽')).toBe(45700.5)
  })

  it('keeps a dash out of the sheet instead of writing it as text', () => {
    // "—" in a column of numbers is a string Excel counts in neither SUM nor AVERAGE, and
    // sorts to the bottom of a column it does not belong to.
    expect(sheet()).toContain('<c r="C3"/>')
    expect(sheet()).not.toContain('>—<')
  })

  it('reconstructs the header span as a merge and types the row as a header', () => {
    const xml = sheet()

    expect(xml).toContain('<mergeCell ref="A1:B1"/>')
    expect(xml).toContain('<mergeCells count="1">')
    // The header cell is bold, and the header row stays put while the body scrolls.
    expect(xml).toContain('<c r="A1" s="1"')
    expect(xml).toContain('state="frozen"')
  })

  it('rounds a percentage into the value Excel formats, not into a text with a sign', () => {
    const rows: TableRow[] = [
      { header: false, cells: [{ text: '12,5%', colspan: 1, rowspan: 1, header: false }] },
    ]

    expect(sheet(rows, false)).toContain('<c r="A1" s="5"><v>0.125</v></c>')
  })

  it('escapes a cell that would otherwise end the element', () => {
    const rows: TableRow[] = [
      { header: false, cells: [{ text: 'A&B <C>', colspan: 1, rowspan: 1, header: false }] },
    ]

    expect(sheet(rows, false)).toContain('A&amp;B &lt;C&gt;')
  })

  it('writes an empty cell as absent, not as a cell holding nothing', () => {
    const rows: TableRow[] = [
      {
        header: false,
        cells: [
          { text: 'н/д', colspan: 1, rowspan: 1, header: false },
          { text: '', colspan: 1, rowspan: 1, header: false },
        ],
      },
    ]

    expect(sheet(rows, false)).not.toContain('inlineStr')
  })
})

describe('a sheet name', () => {
  it('drops the characters Excel refuses and keeps the rest', () => {
    expect(sheetName('Выручка [млн]: 2025/26')).toBe('Выручка млн 2025 26')
    expect(sheetName('   ')).toBe('Таблица')
    expect(sheetName('24 таблицы')).toBe('24 таблицы')
  })

  it('is cut to the 31 characters a workbook allows', () => {
    expect(sheetName('я'.repeat(40))).toHaveLength(31)
  })
})
