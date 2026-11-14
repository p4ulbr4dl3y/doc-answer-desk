/**
 * Text as a reader reads it, in the browser.
 *
 * The server already turns stored markup into text (`plain_text` in the core, on the wire as
 * `snippet_plain` and `text_plain`), so this module holds only what is a reader's decision:
 * a paragraph the OCR column wrapped is one line, a word the layout broke is one word, a
 * quote is finished with `…` when it stops mid-sentence. Nothing here removes markup: a
 * `<td>` that reached the screen is a server defect, not a client task.
 *
 * A dialogue recorded before those fields existed still carries markup in `snippet`; the one
 * compatibility path for it is `legacySnippet`, used where the field may be missing.
 */

/** 《》 around a role name are the same quote as «»; a reader decodes no glyph. */
function normalizeQuotes(text: string): string {
  return text.replace(/《/g, '«').replace(/》/g, '»')
}

const TAG = /<\/?[a-z][^>]*>/giu
const ENTITY = /&(#x?[0-9a-f]+|[a-z]+);/giu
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
const ESCAPED_PAREN = /\\[()[\]]/gu
const HAS_CONTENT = /[\p{L}\p{N}]/u
/** A word broken across two lines by the PDF layout, not a word that ends in a dash. */
const SOFT_HYPHEN = /[\p{L}]-$/u
/** A snippet is evidence, not a log: a legacy `(обрезано)` there is a marker, not a word. */
const TRUNCATED = /(?:\(|\[)\s*обрезано\s*(?:\)|\])/giu // boundary-allow: WB02 ADR-0078

function decodeEntities(text: string): string {
  return text.replace(ENTITY, (whole, name: string) => {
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

/** One line of text, without the marks that are not words. */
function tidyLine(raw: string): string {
  return normalizeQuotes(decodeEntities(raw))
    .replace(ESCAPED_PAREN, '')
    .replace(/\*\*/g, '')
    .replace(/[ \t]+/g, ' ')
    .trim()
}

/** What the server puts in front of a row of a table (`plain.ROW_MARK`, ADR-0098). */
export const ROW_MARK = '| '

/**
 * A passage as a reader reads it. The server already decided where a line ends: `plain_text`
 * joins the wrap of a column and keeps a `\n` only where the page had a new block or a table
 * row. So a line here stays a line, and this only drops what is not a word - a line of
 * punctuation, a line OCR read twice - and keeps the divider that holds a row's cells apart.
 */
export function tidyPassage(text: string): string {
  const lines: string[] = []
  let previous = ''
  for (const raw of text.split('\n')) {
    const line = tidyLine(raw)
    if (!HAS_CONTENT.test(line)) continue
    if (line === previous) continue
    previous = line
    lines.push(line)
  }
  return lines.join('\n').trim()
}

/** The wrap of a column: a line that ends without a stop ran on into the next one. */
function isWrapped(line: string): boolean {
  return Boolean(line) && !/[.!?:;…»)]$/u.test(line)
}

/**
 * A snippet recorded before the server sent plain text: the markup is still in it, and a
 * client that printed it showed `<td>` instead of the numbers. Only an old dialogue takes
 * this path; everything written now arrives through `snippet_plain`.
 */
export function legacySnippet(text: string): string {
  const flat = text
    .replace(TRUNCATED, ' ')
    .replace(/<br\s*\/?>/giu, '\n')
    .replace(TAG, ' ')
  // The page's own line breaks are the only structure an old fragment still has, so here a
  // line that ends mid-sentence is put back together with the one that follows it.
  const lines: string[] = []
  for (const line of tidyPassage(flat).split('\n')) {
    const last = lines.at(-1)
    if (last !== undefined && isWrapped(last)) {
      lines[lines.length - 1] = SOFT_HYPHEN.test(last)
        ? `${last.slice(0, -1)}${line}`
        : `${last} ${line}`
      continue
    }
    lines.push(line)
  }
  return lines.join('\n')
}

/** The passage a citation quotes, from the field the server filled. */
export function snippetText(snippet: string, plain?: string): string {
  const text = tidyPassage(plain || legacySnippet(snippet))
  if (!text) return ''
  return /[.!?…»)]$/.test(text) ? text : `${text}…`
}

export function stripLeadingName(text: string, name: string): string {
  const words = name.trim().split(/\s+/u).filter(Boolean)
  if (words.length === 0) return text
  const pattern = new RegExp(
    `^\\s*${words.map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+')}\\s*[,.:;—–-]?\\s*`,
    'iu',
  )
  const rest = text.replace(pattern, '')
  return rest.trim().length > 0 ? rest : text
}

/** The divider the server puts between two cells of a row (`plain.CELL_DIVIDER`). */
export const CELL_DIVIDER = '\u00a0·\u00a0'

/**
 * A window of text with its table rows taken out.
 *
 * The row an answer matched in is drawn as a grid now, and a grid under a paragraph of
 * `| 1 · Сыр · 228` is the same values twice, the second time in a shape that says nothing
 * about which column is which (ADR-0118). So the text keeps what it alone can say — the
 * heading above the table, the prose around it — and the rows go.
 *
 * The mark is the format, not a guess (ADR-0098): a line that opens with `| ` is a row of a
 * table, and a line that does not is not. Nothing here counts separators, so a cell that
 * contains `·` cannot be mistaken for two cells.
 */
export function withoutTableRows(text: string): string {
  const kept = text.split('\n').filter((line) => !line.trimStart().startsWith(ROW_MARK))
  return tidyPassage(kept.join('\n'))
}
