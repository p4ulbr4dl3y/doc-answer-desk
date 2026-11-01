/**
 * The canonical OCR document, mapped to blocks a component can render as real elements:
 * no `innerHTML`, no HTML from the server, no client-side table parsing.
 *
 * The store already holds pages, typed blocks and parsed tables (ADR-0031); this module
 * only decides what is content and what is page furniture.
 */

import type { Page, PageTable } from '@/api/types'

export type TableCell = { text: string; colspan: number; rowspan: number; header: boolean }
export type TableRow = { cells: TableCell[]; header: boolean }
export type Block = (
  | { kind: 'heading'; text: string }
  | { kind: 'paragraph'; text: string }
  | { kind: 'table'; rows: TableRow[] }
) & {
  /** The OCR's own id: an anchor for the outline, never shown to the reader. */
  id?: string
}

const BR = /<br\s*\/?>/gi
const TAG = /<[^>]+>/g

const ENTITIES: Record<string, string> = {
  nbsp: ' ',
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  laquo: '«',
  raquo: '»',
  mdash: '—',
  ndash: '–',
  deg: '°',
  times: '×',
  hellip: '…',
}

function decodeEntities(text: string): string {
  return text.replace(/&(#x?[0-9a-f]+|[a-z]+);/gi, (whole, name: string) => {
    if (name.startsWith('#')) {
      const code =
        name[1]?.toLowerCase() === 'x'
          ? Number.parseInt(name.slice(2), 16)
          : Number.parseInt(name.slice(1), 10)
      return Number.isFinite(code) && code > 0 && code <= 0x10ffff
        ? String.fromCodePoint(code)
        : whole
    }
    return ENTITIES[name.toLowerCase()] ?? whole
  })
}

/**
 * A block's text is OCR output, not HTML: it may carry inline tags such as `<br/>` or the
 * layout marker `<MERGE>`. Removing markup is presentation, not interpretation; entities
 * are decoded because OCR writes them.
 */
function blockText(text: string): string {
  return decodeEntities(text.replace(BR, '\n').replace(TAG, '')).replaceAll('\u00a0', ' ').trim()
}

/**
 * Navigation furniture is not content: a running title, a page number or a logo repeated
 * on every page is noise in a reader. A figure is skipped too: OCR keeps no image, only an
 * empty block with coordinates, and a blank <img> would be a lie.
 */
const DECORATION = new Set(['header', 'footer', 'page_number', 'figure'])

/** Cell text arrives normalized from the core: unescaped, tag-free, one line per `<br/>`. */
function pageTable(table: PageTable): TableRow[] {
  const rows: TableRow[] = []
  for (const row of table.rows) {
    const cells = row.cells.map((cell) => ({
      text: cell.text,
      colspan: cell.colspan,
      rowspan: cell.rowspan,
      header: cell.header,
    }))
    if (cells.every((cell) => cell.text === '')) continue
    rows.push({ cells, header: cells.every((cell) => cell.header) })
  }
  return rows
}

/**
 * A canonical page, in reading order: `title` is a heading, a table block carries parsed
 * cells, everything else is a paragraph. No markup parsing and no overlap trimming here:
 * the store already holds the document the OCR produced (ADR-0031).
 */
export function pageBlocks(page: Page): Block[] {
  const blocks: Block[] = []
  for (const block of page.blocks) {
    if (DECORATION.has(block.type)) continue
    if (block.tables.length > 0) {
      for (const table of block.tables) {
        const rows = pageTable(table)
        if (rows.length > 0) blocks.push({ kind: 'table', rows, id: block.block_id })
      }
      continue
    }
    const text = blockText(block.text)
    if (!text) continue
    blocks.push({
      kind: block.type === 'title' ? 'heading' : 'paragraph',
      text,
      id: block.block_id,
    })
  }
  return blocks
}

/**
 * The reader already prints the document's name as `h1`; a heading at the top of the first
 * page is often the same line OCR read. Showing both makes the page start twice, so the
 * duplicate is dropped while the page keeps its other headings.
 */
export function withoutLeadingTitle(blocks: Block[], title: string): Block[] {
  const first = blocks[0]
  if (first?.kind !== 'heading') return blocks
  const normalize = (value: string) => value.replace(/\s+/g, ' ').trim().toLocaleLowerCase('ru-RU')
  if (normalize(first.text) !== normalize(title)) return blocks
  return blocks.slice(1)
}

export type Segment = { text: string; hit: boolean }

/** Case-insensitive split for the in-document search; no regex, so OCR symbols are safe. */
export function highlight(text: string, query: string): Segment[] {
  const needle = query.trim().toLocaleLowerCase('ru-RU')
  if (needle.length < 2) return text ? [{ text, hit: false }] : []
  const haystack = text.toLocaleLowerCase('ru-RU')
  const segments: Segment[] = []
  let last = 0
  let index = haystack.indexOf(needle)
  while (index !== -1) {
    if (index > last) segments.push({ text: text.slice(last, index), hit: false })
    segments.push({ text: text.slice(index, index + needle.length), hit: true })
    last = index + needle.length
    index = haystack.indexOf(needle, last)
  }
  if (last < text.length) segments.push({ text: text.slice(last), hit: false })
  return segments
}

export function countHits(blocks: Block[], query: string): number {
  const needle = query.trim().toLocaleLowerCase('ru-RU')
  if (needle.length < 2) return 0
  let total = 0
  for (const block of blocks) {
    const texts =
      block.kind === 'table'
        ? block.rows.flatMap((row) => row.cells.map((cell) => cell.text))
        : [block.text]
    for (const value of texts) {
      const haystack = value.toLocaleLowerCase('ru-RU')
      let index = haystack.indexOf(needle)
      while (index !== -1) {
        total += 1
        index = haystack.indexOf(needle, index + needle.length)
      }
    }
  }
  return total
}
