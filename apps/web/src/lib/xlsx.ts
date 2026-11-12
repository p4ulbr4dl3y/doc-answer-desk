/**
 * A table as an Excel workbook: `.xlsx`, written in the browser.
 *
 * CSV opens in Excel and loses the three things a table from a document is worth. A number
 * arrives as text, so the column of a contract sorts alphabetically and adds up to zero. A
 * merged cell arrives as a hole, because CSV has no merge: the header's span over two years
 * becomes two columns with one title and a blank beside it. A header row arrives as a row.
 * The reader then spends the meeting repairing the sheet instead of reading it.
 *
 * The format is a zip of XML, and the parts a single sheet needs are small enough to write
 * here: no dependency, no server, and the same grid the text exporters already share.
 * Numbers stay numbers, spans become real merges, and the header is typed as a header so
 * Excel's own sort, filter and freeze treat it as one.
 */

import { decimalsOf, digitsOf, fractionOf, isPercent, readNumber } from './number'
import type { ExportRow } from './table'
import { placements, tableSize } from './table'

const encoder = new TextEncoder()

/** Excel refuses a cell longer than 32767 characters; the tail would be dropped silently. */
const MAX_CELL = 32767
/** Excel refuses a sheet name longer than 31 characters. */
const MAX_SHEET = 31
/** A column wide enough for its content and not wider than the window. */
const WIDTH_MIN = 8
const WIDTH_MAX = 0x3c

function bytes(text: string): Uint8Array {
  return encoder.encode(text)
}

/** One string as XML: the five characters that would otherwise end the element. */
function xml(text: string): string {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&apos;')
}

/** A column's name: 0 -> A, 25 -> Z, 26 -> AA. */
export function columnName(index: number): string {
  let name = ''
  let value = index + 1
  while (value > 0) {
    const rest = (value - 1) % 26
    name = String.fromCharCode(65 + rest) + name
    value = Math.floor((value - 1) / 26)
  }
  return name
}

const CRC_TABLE = (() => {
  const table = new Uint32Array(256)
  for (let i = 0; i < 256; i += 1) {
    let value = i
    for (let bit = 0; bit < 8; bit += 1) {
      value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1
    }
    table[i] = value >>> 0
  }
  return table
})()

export function crc32(data: Uint8Array): number {
  let crc = 0xffffffff
  for (const byte of data) {
    crc = CRC_TABLE[(crc ^ byte) & 0xff]! ^ (crc >>> 8)
  }
  return (crc ^ 0xffffffff) >>> 0
}

type Entry = { name: string; data: Uint8Array }

/**
 * A zip of stored entries: the smallest archive Excel, LibreOffice, `unzip` and Python's
 * `zipfile` all accept. Nothing is compressed - a table is small, and a deflate encoder is
 * a dependency this file is written to avoid.
 */
function zip(entries: readonly Entry[]): Uint8Array {
  const parts: Uint8Array[] = []
  const central: Uint8Array[] = []
  let offset = 0

  for (const entry of entries) {
    const name = bytes(entry.name)
    const crc = crc32(entry.data)
    const size = entry.data.length

    const local = new Uint8Array(30 + name.length)
    const header = new DataView(local.buffer)
    header.setUint32(0, 0x04034b50, true)
    header.setUint16(4, 0x14, true)
    // Bit 11 says the name is UTF-8: without it an archive tool guesses a legacy code page.
    header.setUint16(6, 0x0800, true)
    header.setUint16(8, 0, true)
    header.setUint16(10, 0, true)
    header.setUint16(12, 0x21, true)
    header.setUint32(14, crc, true)
    header.setUint32(18, size, true)
    header.setUint32(22, size, true)
    header.setUint16(26, name.length, true)
    header.setUint16(28, 0, true)
    local.set(name, 30)

    const record = new Uint8Array(46 + name.length)
    const entryHeader = new DataView(record.buffer)
    entryHeader.setUint32(0, 0x02014b50, true)
    entryHeader.setUint16(4, 0x14, true)
    entryHeader.setUint16(6, 0x14, true)
    entryHeader.setUint16(8, 0x0800, true)
    entryHeader.setUint16(10, 0, true)
    entryHeader.setUint16(12, 0, true)
    entryHeader.setUint16(14, 0x21, true)
    entryHeader.setUint32(16, crc, true)
    entryHeader.setUint32(20, size, true)
    entryHeader.setUint32(24, size, true)
    entryHeader.setUint16(28, name.length, true)
    entryHeader.setUint16(30, 0, true)
    entryHeader.setUint16(32, 0, true)
    entryHeader.setUint16(34, 0, true)
    entryHeader.setUint16(36, 0, true)
    entryHeader.setUint32(38, 0, true)
    entryHeader.setUint32(42, offset, true)
    record.set(name, 46)

    parts.push(local, entry.data)
    central.push(record)
    offset += local.length + size
  }

  const centralSize = central.reduce((sum, part) => sum + part.length, 0)
  const end = new Uint8Array(22)
  const tail = new DataView(end.buffer)
  tail.setUint32(0, 0x06054b50, true)
  tail.setUint16(8, entries.length, true)
  tail.setUint16(10, entries.length, true)
  tail.setUint32(12, centralSize, true)
  tail.setUint32(16, offset, true)

  const all = [...parts, ...central, end]
  const out = new Uint8Array(all.reduce((sum, part) => sum + part.length, 0))
  let at = 0
  for (const part of all) {
    out.set(part, at)
    at += part.length
  }
  return out
}

/**
 * Reading is for opening, not for editing: no gridlines off, no filters, no colour. The
 * font, the header's bold and the number formats are the whole style table.
 */
const STYLES = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="6">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment horizontal="right"/></xf>
<xf numFmtId="4" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="1" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="10" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>`

/** Style ids in `STYLES`. */
const PLAIN = 0
const HEADER = 1
/** A number Excel has no format for: right-aligned, so a column of them still reads down. */
const RAW = 2
/** `#,##0.00` - two decimals stay two decimals, whether the document wrote them or not. */
const MONEY = 3
/** `0` - a count is a count. */
const INTEGER = 4
/** `0.00%` - the sign is a format here, not a unit. */
const PERCENT = 5

function styleFor(text: string, header: boolean): number {
  if (header) return HEADER
  const value = digitsOf(text)
  if (value === null) return PLAIN
  if (isPercent(text)) return PERCENT
  // The document's decimals are the promise: "45 700,50" that arrives as 45700.5 in a cell
  // formatted `0` reads as 45 701, and a kopeck column is why the table was exported.
  if (decimalsOf(text) > 0) return MONEY
  if (Number.isSafeInteger(value)) return INTEGER
  return RAW
}

/** A cell that holds a number: `<v>` alone, with no `t`, is the one shape Excel sums. */
function numberCell(ref: string, style: number, value: number): string {
  return `<c r="${ref}" s="${style}"><v>${value}</v></c>`
}

function stringCell(ref: string, style: number, text: string): string {
  if (text === '') return `<c r="${ref}" s="${style}"/>`
  return `<c r="${ref}" s="${style}" t="inlineStr"><is><t xml:space="preserve">${xml(
    text.slice(0, MAX_CELL),
  )}</t></is></c>`
}

/**
 * A cell as the format stores it: a number as a value, a dash as an empty cell, everything
 * else as its text.
 *
 * "—" and "н/д" are the ways a document says "no number here". Written as text they poison
 * the column they sit in - `СУММ` counts them as strings, a sort throws them to the end, and
 * a filter on "greater than" has to know about Russian. An empty cell is the same statement
 * with nothing in the way.
 */
export function cellXml(ref: string, text: string, header = false): string {
  const reading = header ? ({ kind: 'text' } as const) : readNumber(text)
  if (reading.kind === 'empty' || text.trim() === '') return `<c r="${ref}"/>`
  const style = styleFor(text, header)
  if (reading.kind === 'text') return stringCell(ref, style, text)
  const value = isPercent(text) ? (fractionOf(text) ?? reading.value) : reading.value
  // 6,09% / 100 is 0.060899999999999996 in binary, and that is what the file would store:
  // invisible under a percent format, visible the moment a reader switches to General.
  return numberCell(ref, style, Number(value.toPrecision(15)))
}

/** `<mergeCell ref="A1:B1"/>` for every span the grid resolves. */
function mergesXml(rows: readonly ExportRow[]): string {
  const { found } = placements(rows)
  const refs = found
    .filter(({ cell }) => (cell.colspan ?? 1) > 1 || (cell.rowspan ?? 1) > 1)
    .map(({ row, col, cell }) => {
      const from = `${columnName(col)}${row + 1}`
      const to = `${columnName(col + Math.max(1, cell.colspan ?? 1) - 1)}${
        row + Math.max(1, cell.rowspan ?? 1)
      }`
      return `<mergeCell ref="${from}:${to}"/>`
    })
  return refs.length > 0 ? `<mergeCells count="${refs.length}">${refs.join('')}</mergeCells>` : ''
}

/** The widest text of each column, clamped: enough for the header, not a screen wide. */
function columnsXml(rows: readonly ExportRow[]): string {
  const { found, width } = placements(rows)
  const widest = Array.from({ length: width }, () => WIDTH_MIN)
  for (const { col, cell } of found) {
    const longest = Math.max(...cell.text.split('\n').map((line) => line.length), WIDTH_MIN - 2)
    widest[col] = Math.max(widest[col] ?? WIDTH_MIN, longest + 2)
  }
  const columns = widest.map(
    (size, index) =>
      `<col min="${index + 1}" max="${index + 1}" width="${Math.min(WIDTH_MAX, size)}" customWidth="1"/>`,
  )
  return `<cols>${columns.join('')}</cols>`
}

/**
 * The worksheet.
 *
 * `sheetData` carries one `<c>` per occupied slot: a merged cell's other slots are empty
 * and stay absent, which is what `mergeCells` at the end of the sheet declares. A cell whose
 * text is "—" or "н/д" is written as text - the reading of a value already decided it was
 * not one, and a spreadsheet is not the place to guess again.
 */
function sheetXml(rows: readonly ExportRow[], header: boolean): string {
  const { found } = placements(rows)
  const { height } = tableSize(rows)
  const lines: string[] = []
  let column = 0

  for (let row = 0; row < height; row += 1) {
    const cells = found.filter((placement) => placement.row === row)
    if (cells.length === 0) continue
    lines.push(
      `<row r="${row + 1}"${header && row === 0 ? ' ht="20" customHeight="1"' : ''}>${cells
        .map(({ col, cell }) =>
          cellXml(`${columnName(col)}${row + 1}`, cell.text, header && row === 0),
        )
        .join('')}</row>`,
    )
    column = Math.max(column, ...cells.map(({ col }) => col + 1))
  }

  // The order of these children is fixed by the schema - `sheetPr`, `dimension`,
  // `sheetViews`, `cols`, `sheetData`, `mergeCells`. A file with them in another order is
  // one Excel may refuse to open, and the reader sees "unreadable content" instead of a
  // table, so the element order here is a contract, not a style.
  const views = header
    ? '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/><selection pane="bottomLeft" activeCell="A2" sqref="A2"/></sheetView></sheetViews>'
    : '<sheetViews><sheetView workbookViewId="0"/></sheetViews>'
  return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><dimension ref="A1:${columnName(
    Math.max(0, column - 1),
  )}${Math.max(1, height)}"/>${views}${columnsXml(rows)}<sheetData>${lines.join(
    '',
  )}</sheetData>${mergesXml(rows)}</worksheet>`
}

/**
 * A name Excel accepts.
 *
 * Excel refuses `: \ / ? * [ ]` in a sheet name, and a name that is only a quote or only
 * spaces. A caption is exactly the kind of text that contains them - "Выручка, [млн]" - so
 * the sheet takes the readable part and falls back to a plain name rather than to an error
 * the reader cannot see.
 */
export function sheetName(text: string): string {
  const clean = text
    .replace(/[:\\/?*[\]]/gu, ' ')
    .replace(/\s+/gu, ' ')
    .trim()
  return (clean === '' || clean === "'" ? 'Таблица' : clean).slice(0, MAX_SHEET)
}

/** The five parts every workbook needs, plus the sheet. */
function packageXml(rawName: string, header: boolean, rows: readonly ExportRow[]): Entry[] {
  const name = xml(sheetName(rawName))
  return [
    {
      name: '[Content_Types].xml',
      data: bytes(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
</Types>`),
    },
    {
      name: '_rels/.rels',
      data: bytes(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>`),
    },
    {
      name: 'xl/workbook.xml',
      data: bytes(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets><sheet name="${name}" sheetId="1" r:id="rId1"/></sheets>
</workbook>`),
    },
    {
      name: 'xl/_rels/workbook.xml.rels',
      data: bytes(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>`),
    },
    { name: 'xl/styles.xml', data: bytes(STYLES) },
    { name: 'xl/worksheets/sheet1.xml', data: bytes(sheetXml(rows, header)) },
  ]
}

/**
 * Whether the first row labels the table.
 *
 * The screen already decided that - `splitHeader` reads the stored header flags - and the
 * file must agree with the page. A writer that guessed from `rows.length` would freeze and
 * bold a data row in every table whose first row was not flagged.
 */
type Options = { sheetName?: string | undefined; header?: boolean | undefined }

/** The workbook as the bytes a download needs. */
export function toXlsx(rows: readonly ExportRow[], options: Options = {}): Uint8Array {
  return zip(packageXml(options.sheetName ?? 'Таблица', options.header ?? false, rows))
}

export function xlsxBlob(rows: readonly ExportRow[], options: Options = {}): Blob {
  return new Blob([toXlsx(rows, options) as unknown as BlobPart], {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  })
}
