/**
 * The table, written back as the markup the server reads.
 *
 * Markup is the transport, and the round trip is closed on the server: `PageView.to_page`
 * rebuilds a block's `tables` by parsing its `text` and never trusts the tables a client
 * sends, so a grid that changed the cells and left the markup alone would be thrown away on
 * the way in (ADR-0106). The grid therefore owns both halves of the block: the cells the
 * reader sees and the markup they are written as.
 *
 * The shape is the OCR engine's own - `<table><tr><td>`, spans as attributes, a line break as
 * `<br/>` - because it is the shape `parse_tables` was written against and the shape of every
 * table already in the store. The client writes it here and nowhere else; nothing in this file
 * reads markup back (`WB03`, ADR-0067).
 */

import type { TableCell, TableRow } from './page-table'

/** `&` and `<` in a cell are the document's letters, not the markup's structure. */
export function escapeCell(text: string): string {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replace(/\r\n|\r|\n/g, '<br/>')
}

/** The span a cell declares, or nothing when it covers one slot. */
function span(cell: TableCell): string {
  const attributes: string[] = []
  if (cell.colspan > 1) attributes.push(` colspan="${cell.colspan}"`)
  if (cell.rowspan > 1) attributes.push(` rowspan="${cell.rowspan}"`)
  return attributes.join('')
}

function cellMarkup(cell: TableCell): string {
  const tag = cell.header ? 'th' : 'td'
  const open = `<${tag}${span(cell)}>` // boundary-allow: WB03 ADR-0106
  const close = `</${tag}>` // boundary-allow: WB03 ADR-0106
  return `${open}${escapeCell(cell.text)}${close}`
}

function rowMarkup(row: TableRow): string {
  const open = '<tr>' // boundary-allow: WB03 ADR-0106
  const close = '</tr>' // boundary-allow: WB03 ADR-0106
  return `${open}${row.cells.map(cellMarkup).join('')}${close}`
}

/** The whole table as one markup string, in the engine's own shape. */
export function tableMarkup(rows: readonly TableRow[]): string {
  const open = '<table>' // boundary-allow: WB03 ADR-0106
  const close = '</table>' // boundary-allow: WB03 ADR-0106
  return `${open}${rows.map(rowMarkup).join('')}${close}`
}

/** One `<table>` of a block, as the server's own parser finds it. */
const FIRST_TABLE = /<table\b[^>]*>[\s\S]*?<\/table\s*>/i // boundary-allow: WB03 ADR-0106

/**
 * A block's markup with its table rewritten, or with the table added where it had none.
 *
 * A block is markup with a table inside it - a heading, a sentence, the table - and a
 * correction changes the table, not the block. The table is found by the same rule the
 * server's parser uses to find it, and a block whose table was never parseable keeps the
 * text it had and gains one.
 */
export function withTable(text: string, markup: string): string {
  if (FIRST_TABLE.test(text)) return text.replace(FIRST_TABLE, markup)
  return [text.trim(), markup].filter(Boolean).join('\n')
}
