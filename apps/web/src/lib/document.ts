/**
 * OCR output is half text, half markup: paragraphs separated by newlines, tables as
 * `<table><tr><td>` with `<br/>` inside a cell. Showing that as a string is what makes a
 * scanned act unreadable, so this module turns it into blocks a component can render as
 * real elements - no `innerHTML`, no HTML from the server.
 */

import type { Page, PageTable } from '@/api/types'

export type TableCell = { text: string; colspan: number; rowspan: number; header: boolean }
export type TableRow = { cells: TableCell[]; header: boolean }
export type Block =
  | { kind: 'heading'; text: string }
  | { kind: 'paragraph'; text: string }
  | { kind: 'table'; rows: TableRow[] }

const TABLE = /<table[^>]*>([\s\S]*?)<\/table>/gi
const ROW = /<tr[^>]*>([\s\S]*?)<\/tr>/gi
const CELL = /<t([dh])([^>]*)>([\s\S]*?)<\/t\1>/gi
const BR = /<br\s*\/?>/gi
const TAG = /<[^>]+>/g
const PAGE = /<\/?PAGE>/gi
const SPAN = /(col|row)span\s*=\s*"?(\d+)"?/gi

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

function stripInline(html: string): string {
  return decodeEntities(html.replace(BR, '\n').replace(TAG, ''))
    .replaceAll('\u00a0', ' ')
    .replace(/\*\*/g, '')
}

function cellText(html: string): string {
  return decodeEntities(html.replace(BR, '\n').replace(TAG, ' '))
    .split('\n')
    .map((line) => line.replace(/[ \t\u00a0]+/g, ' ').trim())
    .join('\n')
    .replace(/\*\*/g, '')
    .replace(/^\n+|\n+$/g, '')
}

function parseTable(html: string): TableRow[] {
  const rows: TableRow[] = []
  for (const row of html.matchAll(new RegExp(ROW.source, ROW.flags))) {
    const cells: TableCell[] = []
    let header = true
    for (const cell of (row[1] ?? '').matchAll(new RegExp(CELL.source, CELL.flags))) {
      const attrs = cell[2] ?? ''
      let colspan = 1
      let rowspan = 1
      for (const span of attrs.matchAll(new RegExp(SPAN.source, SPAN.flags))) {
        const value = Number.parseInt(span[2] ?? '', 10)
        if (!Number.isFinite(value) || value < 1) continue
        if ((span[1] ?? '').toLowerCase() === 'col') colspan = Math.min(value, 40)
        else rowspan = Math.min(value, 200)
      }
      // Group 1 is the single letter after `<t` (`d` or `h`), not the element name.
      const isHeader = (cell[1] ?? '').toLowerCase() === 'h'
      if (!isHeader) header = false
      const text = cellText(cell[3] ?? '')
      if (text) cells.push({ text, colspan, rowspan, header: isHeader })
    }
    if (cells.length > 0) rows.push({ cells, header })
  }
  return rows
}

function isHeading(text: string): boolean {
  if (text.includes('\n')) return false
  if (text.length > 90) return false
  const letters = text.replace(/[^\p{L}]/gu, '')
  if (letters.length < 3) return false
  return text.endsWith(':') || letters === letters.toLocaleUpperCase('ru-RU')
}

function paragraphs(text: string): Block[] {
  const blocks: Block[] = []
  const chunks = stripInline(text).split(/\n[ \t]*\n+/)
  for (const chunk of chunks) {
    const value = chunk.replace(/\n{3,}/g, '\n\n').trim()
    if (!value) continue
    blocks.push(
      isHeading(value) ? { kind: 'heading', text: value } : { kind: 'paragraph', text: value },
    )
  }
  return blocks
}

/** Text plus tables, in reading order. Malformed markup degrades to text, never throws. */
export function parseDocument(input: string): Block[] {
  const text = input.replace(PAGE, '').replace(/\r\n?/g, '\n')
  const blocks: Block[] = []
  let last = 0
  for (const match of text.matchAll(new RegExp(TABLE.source, TABLE.flags))) {
    const start = match.index ?? 0
    blocks.push(...paragraphs(text.slice(last, start)))
    last = start + match[0].length
    const rows = parseTable(match[1] ?? '')
    if (rows.length > 0) blocks.push({ kind: 'table', rows })
    else blocks.push(...paragraphs(cellText(match[1] ?? '')))
  }
  blocks.push(...paragraphs(text.slice(last)))
  return blocks
}

/**
 * Chunks overlap by design so a sentence is not cut in half at a boundary. Rendering them
 * back to back repeats those sentences, so the shared prefix of the next chunk is dropped.
 */
export function trimOverlap(previous: string | undefined, text: string): string {
  if (!previous || !text) return text
  const limit = Math.min(previous.length, text.length, 800)
  for (let size = limit; size >= 24; size -= 1) {
    if (previous.endsWith(text.slice(0, size))) {
      return text.slice(size).replace(/^\s+/, '')
    }
  }
  return text
}

/**
 * Navigation furniture is not content: a running title, a page number or a logo repeated
 * on every page is noise in a reader. A figure is skipped too: OCR keeps no image, only an
 * empty block with coordinates, and a blank <img> would be a lie.
 */
const DECORATION = new Set(['header', 'footer', 'page_number', 'figure'])

function pageTable(table: PageTable): TableRow[] {
  const rows: TableRow[] = []
  for (const row of table.rows) {
    const cells = row.cells.map((cell) => ({
      text: cellText(cell.text),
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
        if (rows.length > 0) blocks.push({ kind: 'table', rows })
      }
      continue
    }
    const text = stripInline(block.text).trim()
    if (!text) continue
    blocks.push(block.type === 'title' ? { kind: 'heading', text } : { kind: 'paragraph', text })
  }
  return blocks
}

/** The first real heading, which names the act better than a file name ever will. */
export function firstHeading(blocks: Block[]): string | null {
  for (const block of blocks) {
    if (block.kind === 'heading' && block.text) return block.text
  }
  return null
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
