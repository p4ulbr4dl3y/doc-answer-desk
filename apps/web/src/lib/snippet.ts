/**
 * A stored fragment, rendered as text.
 *
 * OCR keeps the shape of a page in the fragment: a table arrives as `<tr><td>`, a paragraph
 * is a run of lines, a word broken by the layout ends in a dash. A panel that shows a
 * fragment has to turn that back into something readable — but it is a different job from
 * laying out the answer, which is why it lives here and `answer.ts` stays about prose.
 */

/** 《》 around a role name are the same quote as «»; a reader decodes no glyph. */
function normalizeQuotes(text: string): string {
  return text.replace(/《/g, '«').replace(/》/g, '»')
}

/** A snippet is evidence, not a log: a legacy `(обрезано)` there is a marker, not a word. */
const TRUNCATED = /(?:\(|\[)\s*обрезано\s*(?:\)|\])/giu

const HTML_TAG = /<\/?[a-z][^>]*>/giu
const ESCAPED_PAREN = /\\[()[\]]/gu
const HAS_CONTENT = /[\p{L}\p{N}]/u

const TAG = /<\/?([a-z][a-z0-9]*)\b[^>]*>/giu
/** Rows and blocks end a line; these are the tags OCR puts between two passages. */
const BLOCK_TAG = new Set([
  'p',
  'div',
  'li',
  'ul',
  'ol',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'table',
  'thead',
  'tbody',
  'tfoot',
  'caption',
  'section',
  'article',
  'blockquote',
  'pre',
])
/**
 * The marker left between two cells of a row. It becomes a divider only at the end of the
 * cleaning, after the pass that turns every non-breaking space into a plain one.
 */
const CELL = '\u0000'
/**
 * The divider itself, non-breaking on both sides: a line that begins with it reads as a
 * bullet nobody asked for, and a line that ends with it reads as a typo. The break belongs
 * to the words inside a cell.
 */
const CELL_MARK = '\u00a0·\u00a0'
/** A word broken across two lines by the PDF layout, not a word that ends in a dash. */
const SOFT_HYPHEN = /[\p{L}]-$/u

/** A run of the fragment: a row of a table, or text that is not in a table. */
type Piece = { text: string; row: boolean }

/**
 * A table in a stored fragment is `<tr><td>` markup. Replacing the tags with spaces welds
 * the row into one string — "20417+20418+324-32404+458-45818" is a row of three numbers,
 * and nothing in the text says so any more. Rows come back as rows, so a fragment still
 * shows which number stood under which heading without a table element.
 *
 * A chunk is cut to the retrieval budget and often stops mid-table, so the walk assumes
 * nothing: an unclosed `<td>` is ended by the next one, an opening `<tr>` ends the row
 * before it, and a tag without its closing partner is read the same way.
 */
function flattenMarkup(text: string): Piece[] {
  const pieces: Piece[] = []
  /** Text outside any row: headings, sentences, the page around the table. */
  let loose = ''
  /** The cells of the row being read, or null when there is no open row. */
  let row: string[] | null = null
  let inCell = false
  let last = 0

  const flush = () => {
    if (loose.trim()) pieces.push({ text: loose, row: false })
    loose = ''
    if (row) {
      const cells = row.map((cell) => cell.trim()).filter(Boolean)
      // Every cell keeps its divider, including the second one: a name and its value joined
      // by a space read as a sentence ("из них: задолженность 20317+20418"), and the reader
      // has no way back to the two columns it came from.
      if (cells.length) pieces.push({ text: cells.join(CELL), row: true })
      row = null
    }
  }

  for (const match of text.matchAll(TAG)) {
    const between = text.slice(last, match.index)
    if (inCell && row) row[row.length - 1] += between
    else loose += between
    last = match.index + match[0].length
    const name = (match[1] ?? '').toLowerCase()
    const closing = match[0].startsWith('</')

    if (name === 'tr') {
      // A row ends at its close tag, and at a new open tag if the source dropped the close.
      if (closing || row) flush()
      if (!closing) row = []
      inCell = false
      continue
    }
    if (name === 'td' || name === 'th') {
      if (!closing) {
        // Every opening tag starts a cell, whether or not the previous one was closed.
        row ??= []
        row.push('')
        inCell = true
      } else {
        inCell = false
      }
      continue
    }
    if (name === 'br') {
      // A line break inside a cell splits a value in two; a break between them is a line.
      // A word the layout broke with a hyphen is one word and is put back together.
      if (inCell && row) {
        const cell = (row[row.length - 1] ?? '').trimEnd()
        row[row.length - 1] = SOFT_HYPHEN.test(cell) ? cell.slice(0, -1) : `${cell} `
      } else {
        loose += '\n'
      }
      continue
    }
    if (BLOCK_TAG.has(name)) {
      if (inCell && row) row[row.length - 1] += ' '
      else loose += '\n'
    }
  }
  const tail = text.slice(last)
  if (inCell && row) row[row.length - 1] += tail
  else loose += tail
  flush()
  return pieces
}

/** One line of OCR, without the marks that are not text. */
function tidyLine(raw: string): string {
  return normalizeQuotes(raw)
    .replace(HTML_TAG, ' ')
    .replace(ESCAPED_PAREN, '')
    .replace(/\*\*/g, '')
    .replace(/\u00a0/g, ' ')
    .replace(/[ \t]+/g, ' ')
    .trim()
}

/**
 * A quoted passage is OCR text too: markup that leaked into a cell, escaped brackets and
 * lines holding only punctuation are noise, not evidence. Repeated lines are collapsed
 * because OCR often reads the same running fragment twice; a word is never dropped.
 *
 * The line breaks are OCR's, not the author's: the PDF layout wraps a sentence wherever
 * the column ends, so a paragraph is put back together and only a table row keeps its own
 * line. A word the layout broke with a hyphen is rejoined, because "Пояс- нения" reads as
 * a typo rather than as a line that ended there.
 */
export function cleanSnippet(text: string): string {
  const lines: string[] = []
  let paragraph = ''
  let previous = ''

  const endParagraph = () => {
    if (paragraph) lines.push(paragraph)
    paragraph = ''
  }

  for (const piece of flattenMarkup(text.replace(TRUNCATED, ' '))) {
    for (const raw of piece.text.split('\n')) {
      const line = tidyLine(raw)
      if (!HAS_CONTENT.test(line)) continue
      if (line === previous) continue
      previous = line
      if (piece.row) {
        // A row can begin with the word the column broke off the line above it.
        if (SOFT_HYPHEN.test(paragraph)) {
          paragraph = `${paragraph.slice(0, -1)}${line}`
          continue
        }
        endParagraph()
        lines.push(line)
        continue
      }
      if (!paragraph) paragraph = line
      else if (SOFT_HYPHEN.test(paragraph)) paragraph = `${paragraph.slice(0, -1)}${line}`
      else paragraph = `${paragraph} ${line}`
    }
  }
  endParagraph()
  return lines.join('\n').replaceAll(CELL, CELL_MARK).trim()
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

/**
 * A stored snippet is a fragment cut to the retrieval budget, so it often stops in the
 * middle of a word. The ellipsis says the sentence goes on; without it the dock looks
 * like it lost text rather than like it is quoting.
 */
export function snippetText(snippet: string): string {
  const text = cleanSnippet(snippet)
  if (!text) return ''
  return /[.!?…»)]$/.test(text) ? text : `${text}…`
}
