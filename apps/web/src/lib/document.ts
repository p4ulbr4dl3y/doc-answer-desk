/**
 * The canonical OCR document, mapped to blocks a component can render as real elements:
 * no `innerHTML`, no HTML from the server, no client-side table parsing.
 *
 * The store already holds pages, typed blocks and parsed tables (ADR-0031); this module
 * only decides what is content and what is page furniture.
 */

import type { Page, PageTable } from '@/api/types'

import { bboxFraction, type FractionRect } from './bbox'
import { foldYo, foldYoInPlace, wordStem } from './match'
import {
  hasHeaderRow,
  pageTable,
  tableMeta,
  type TableLayoutMeta,
  type TableRow,
} from './page-table'

export type { TableCell, TableLayoutMeta, TableRow } from './page-table'

export type Block = (
  | { kind: 'heading'; text: string }
  | { kind: 'paragraph'; text: string }
  | { kind: 'code'; text: string }
  /** A footnote: the page's own remark, which can be longer than the page it annotates. */
  | { kind: 'note'; text: string }
  | { kind: 'table'; rows: TableRow[]; tableMeta?: TableLayoutMeta }
) & {
  /** The OCR's own id: an anchor for the outline, never shown to the reader. */
  id?: string
  /** This block is the next line of the block above, not a new paragraph. */
  tight?: boolean
  /**
   * How tall the OCR measured this block, as a fraction of its page.
   *
   * It is the only hierarchy a heading arrives with: the engine says "title", never "title
   * of what". A section break is bigger than a subheading on the page itself, so the size
   * the page was read at is what an outline can honestly say about level — and a page that
   * was never measured says nothing at all.
   */
  size?: number
}

/**
 * A block's text arrives as the reader reads it: the server sends `text_plain` next to the
 * stored markup (`plain_text`, ADR-0031), so nothing here removes tags or decodes entities.
 *
 * What is left is the layout: a heading sometimes arrives with its markdown marker still
 * attached, and a space before a comma is the column boundary, not the language.
 */
function blockText(text: string): string {
  return text
    .replace(/(^|\n)#{1,6}\s+/g, '$1')
    .replace(/[ \t\n]+([,.;:!?])/g, '$1')
    .trim()
}

/**
 * Navigation furniture is not content: a running title, a page number or a logo repeated
 * on every page is noise in a reader. A figure is skipped too: OCR keeps no image, only an
 * empty block with coordinates, and a blank <img> would be a lie.
 */
const DECORATION = new Set(['header', 'footer', 'page_number'])

function parseFencedCode(raw: string): string | null {
  const trimmed = raw.trim()
  if (!trimmed.startsWith('```') || !trimmed.endsWith('```') || trimmed.length < 6) {
    return null
  }
  const newline = trimmed.indexOf('\n')
  if (newline < 0) return null
  const inner = trimmed.slice(newline + 1, -3).replace(/\n$/, '')
  return inner.length > 0 ? inner : null
}

/**
 * How long a note has to be before it stops being a remark and becomes a document of its
 * own. The Constitution's last page carries a footnote of 24 182 characters — a list of
 * every publication date the article was amended in — which as one paragraph made the page
 * eleven screens tall. A note longer than this is offered, not printed.
 */
export const NOTE_CHARS = 600

/**
 * A canonical page, in reading order: `title` is a heading, a table block carries parsed
 * cells, a `footnote` is a note, everything else is a paragraph. No markup parsing and no
 * overlap trimming here: the store already holds the document the OCR produced (ADR-0031).
 */
/**
 * How many lines the OCR read in a block. A box is as tall as the lines it holds, so the
 * box is divided by this before two headings are compared: a two-line subheading is not a
 * section title, it is one subheading that wrapped where the page wrapped it.
 */
function lineCount(text: string): number {
  const lines = text.split('\n').filter((line) => line.trim().length > 0).length
  return Math.max(1, lines)
}

/**
 * A heading is a section break when it was typeset this much bigger than the list's own
 * median heading. Fewer than `SECTION_MIN` measured headings are not a distribution, and a
 * list where every heading was set at one size has no sections to draw — both return 0,
 * which means "one flat list" everywhere the outline is drawn.
 */
export const SECTION_MIN = 8
export const SECTION_RATIO = 1.35

/** The size above which an outline entry breaks the list into sections, or 0 for none. */
export function sectionBreak(sizes: readonly number[]): number {
  const measured = sizes.filter((size) => size > 0).sort((left, right) => left - right)
  if (measured.length < SECTION_MIN) return 0
  const median = measured[Math.floor(measured.length / 2)] ?? 0
  const largest = measured[measured.length - 1] ?? 0
  // A threshold nothing reaches is not a level, it is arithmetic: a list set at one size
  // has no sections, and saying so is cheaper for every reader of this function than
  // leaving them to compare.
  const threshold = median * SECTION_RATIO
  return largest >= threshold ? threshold : 0
}

export function pageBlocks(page: Page): Block[] {
  const blocks: Block[] = []
  let last: FractionRect | null = null
  let lastKind: Block['kind'] | undefined
  for (const block of page.blocks) {
    if (block.kind === 'decoration' || DECORATION.has(block.type)) continue
    if (block.tables.length > 0) {
      for (const table of block.tables) {
        const rows = pageTable(table)
        if (rows.length > 0) {
          const meta = tableMeta(table)
          blocks.push({
            kind: 'table',
            rows,
            id: block.block_id,
            ...(meta ? { tableMeta: meta } : {}),
          })
          last = null
          lastKind = 'table'
        }
      }
      continue
    }
    const rawCandidate = (block.text_plain || block.text).trim()
    const fenced = parseFencedCode(rawCandidate) ?? parseFencedCode(block.text)
    if (fenced !== null) {
      blocks.push({ kind: 'code', text: fenced, id: block.block_id })
      last = null
      lastKind = 'code'
      continue
    }
    const text = blockText(block.text_plain || block.text.replace(/<[^>]*>/g, ' '))
    if (!text) continue
    const kind =
      block.kind === 'heading' || block.type === 'title'
        ? 'heading'
        : block.kind === 'note' || block.type === 'footnote' || block.type === 'figure'
          ? 'note'
          : block.kind === 'code'
            ? 'code'
            : 'paragraph'
    const rect = bboxFraction(block.bbox, page)
    const tight =
      block.tight ||
      (kind === 'paragraph' && lastKind === 'paragraph' && rect !== null && isNextLine(last, rect))
    blocks.push({
      kind,
      text,
      id: block.block_id,
      ...(tight ? { tight } : {}),
      ...(kind === 'heading' && rect ? { size: rect.height / lineCount(text) } : {}),
    })
    last = rect
    lastKind = kind
  }
  return blocks
}

/**
 * Two blocks are consecutive lines when the page left less than half a line between them.
 * The OCR cuts a ragged block - a signature, an address, a caption - into one block per
 * line, and rendering each as its own paragraph turned a page into a poem: every line a
 * stanza, every gap the height of a paragraph break. The whitespace on the page is the
 * only honest signal, so it decides, and the text never has to be guessed at.
 *
 * A page without geometry says nothing and nothing is joined: unmeasured is not the same
 * as touching.
 */
function isNextLine(previous: FractionRect | null, block: FractionRect): boolean {
  if (!previous) return false
  const gap = block.y - (previous.y + previous.height)
  return gap >= 0 && gap < 0.55 * block.height
}

/**
 * The reader already prints the document's name as `h1`; a heading at the top of the first
 * page is often the same line OCR read. Showing both makes the page start twice, so the
 * duplicate is dropped while the page keeps its other headings.
 *
 * Unless the sentence goes on. OCR splits many titles in two — `ОБЗОР` as a heading and
 * `правовых позиций, отраженных в судебных актах…` as the paragraph under it — and the
 * leftover starts mid-phrase in lower case. A heading whose next line continues it is not
 * a repeat of the name: it is the first word of the page's own title, and the page keeps
 * it (the scan beside it shows the same two lines).
 */
export function withoutLeadingTitle(blocks: Block[], title: string): Block[] {
  const first = blocks[0]
  if (first?.kind !== 'heading') return blocks
  if (normalizeText(first.text) !== normalizeText(title)) return blocks
  const next = blocks[1]
  const continues =
    next !== undefined && next.kind !== 'table' && /^[a-zа-яё]/.test(next.text.trim())
  if (continues) return blocks
  return blocks.slice(1)
}

function normalizeText(value: string): string {
  return value.replace(/\s+/g, ' ').trim().toLocaleLowerCase('ru-RU')
}

/**
 * The OCR usually repeats the document's own name as the first heading, and that name is
 * already the page's H1. The copy is dropped on the first page that actually carries it —
 * not on page one: a cover read as headers and a figure only leaves the real title on the
 * third page, and stripping a page that has no heading strips nothing and fixes nothing.
 */
export function stripLeadingTitle<P extends { blocks: Block[] }>(
  pages: readonly P[],
  title: string,
): P[] {
  if (!title.trim()) return [...pages]
  const index = pages.findIndex((page) => withoutLeadingTitle(page.blocks, title) !== page.blocks)
  if (index < 0) return [...pages]
  const page = pages[index]
  if (!page) return [...pages]
  const next = [...pages]
  next[index] = { ...page, blocks: withoutLeadingTitle(page.blocks, title) }
  return next
}

export type Segment = { text: string; hit: boolean }

/**
 * Russian inflects the end of a word, so a query word is matched by its stem: "сроки
 * оплаты" must mark "Срок ... оплата", or a search marks nothing on the very pages it
 * found. The stem is the word with the inflection cut off, not a dictionary lemma.
 *
 * The rule itself lives in `./match`, next to the server's copy of it: a screen that
 * stemmed one way and a server that matched another way produced rows called exact matches
 * with no mark in them.
 */
export function stem(token: string): string {
  return wordStem(token)
}

/**
 * The words a query is made of. A person typing "сроки оплаты" expects both words marked,
 * not the phrase: a marked fragment is where the words are, and the words are separate.
 * Punctuation is not a word, two-letter floor, no duplicates, longest first so a longer
 * stem wins over a shorter one at the same position.
 */
export function queryTokens(query: string): string[] {
  const words = foldYo(query).split(/[^\p{L}\p{N}]+/u)
  // A stem of one letter would mark half a page; two is the floor the server uses too.
  const stems = new Set(words.filter((word) => word.length >= 2).map((word) => stem(word)))
  return [...stems]
    .filter((value) => value.length >= 2)
    .sort((left, right) => right.length - left.length)
}

function escapePattern(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/**
 * One pattern for every word, so the text is walked once and no mark nests in another.
 * A stem may only start where a word starts: "ндс" is inside "конденсат", and a search
 * for a three-letter acronym must not report a bank's report on condensate as a place
 * where it appears. Russian inflects the end of a word, not the beginning, so anchoring
 * the start costs nothing the stem was there for.
 */
export function queryPattern(query: string): RegExp | null {
  const tokens = queryTokens(query)
  if (tokens.length === 0) return null
  return new RegExp(`(?<![\\p{L}\\p{N}])(${tokens.map(escapePattern).join('|')})`, 'giu')
}

const WORD = /[\p{L}\p{N}]/u

/**
 * A stem matches inside a word, so the match is grown back to the whole word on both
 * sides: marking "Опасн" in "Опасный" is a fragment of a highlight, not a highlight.
 */
function wholeWord(text: string, start: number, end: number): [number, number] {
  let from = start
  let to = end
  while (from > 0 && WORD.test(text[from - 1] ?? '')) from -= 1
  while (to < text.length && WORD.test(text[to] ?? '')) to += 1
  return [from, to]
}

/** Case-insensitive split for the in-document search; OCR symbols are escaped, not trusted. */
export function highlight(text: string, query: string): Segment[] {
  const pattern = queryPattern(query)
  if (!pattern) return text ? [{ text, hit: false }] : []
  // The pattern is folded (`ё` → `е`), so the text it is matched against is folded the same
  // way - length for length, index for index, so a match still maps onto the original. The
  // row prints `text`; only the search sees the folded twin.
  const folded = foldYoInPlace(text)
  const segments: Segment[] = []
  let last = 0
  for (const match of folded.matchAll(pattern)) {
    const [from, to] = wholeWord(folded, match.index, match.index + match[0].length)
    if (from < last) continue
    if (from > last) segments.push({ text: text.slice(last, from), hit: false })
    segments.push({ text: text.slice(from, to), hit: true })
    last = to
  }
  if (last < text.length) segments.push({ text: text.slice(last), hit: false })
  return segments
}

/** How many times the words of the query are found in one text. */
export function matchCount(text: string, pattern: RegExp): number {
  let total = 0
  let match = pattern.exec(text)
  while (match) {
    total += 1
    // A zero-length match would loop forever; the pattern never produces one, but a
    // caller may pass its own.
    pattern.lastIndex = match.index + Math.max(match[0].length, 1)
    match = pattern.exec(text)
  }
  pattern.lastIndex = 0
  return total
}

/**
 * What a person reads of a block, where the screen has no table to draw.
 *
 * The server sends both the stored markup and its plain twin (`text_plain`), and the twin is
 * the only one a reader can use: the scan hover and the editor's caption showed
 * `<table><tr><td>` for a table block, which is the one place in the product where markup
 * reached the screen (ADR-0098). The markup is still what the editor saves back; this is what
 * anything else prints.
 */
export function blockReads(block: {
  text: string
  text_plain?: string | null | undefined
}): string {
  const plain = (block.text_plain ?? '').trim()
  return plain || block.text
}

/**
 * Whether a block is a table whose first row is its header.
 *
 * A table shown as text - the hover on a scan, the quote under a reading - is still read by
 * its columns: the row that names them is not a row of data, and the screen says so wherever
 * it shows the rows (ADR-0104). The answer comes from the table's own rows, not from the
 * first line of its text, which is a line the server had already joined.
 */
export function blockHead(block: {
  type: string
  tables?: readonly PageTable[] | undefined
}): boolean {
  if (block.type !== 'table') return false
  const table = block.tables?.[0]
  return table ? hasHeaderRow(pageTable(table)) : false
}

/**
 * Unique ids for the blocks a page draws.
 *
 * One store block can hold several `<table>`s, and `pageBlocks` gives every table of it the
 * block's id: the page then had two elements with `id="block-7"`, and a citation that names
 * that block scrolled to the first table whatever the second one said. On a page read as
 * columns a block may also arrive twice. Suffixes keep the first block's id exactly what a
 * citation names, and make every later copy findable on its own.
 */
export function blockIds(blocks: readonly Block[]): string[] {
  const used = new Map<string, number>()
  return blocks.map((block) => {
    const base = block.id ?? ''
    if (!base) return ''
    const seen = used.get(base) ?? 0
    used.set(base, seen + 1)
    return seen === 0 ? base : `${base}-${seen + 1}`
  })
}
