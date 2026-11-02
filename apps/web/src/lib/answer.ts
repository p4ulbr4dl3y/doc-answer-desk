/**
 * The answerer's prose is written for a log, not for a reader: it marks evidence with
 * `[chunk_id]` and prefixes a cut fragment with `(обрезано)`. This module turns that into
 * what a person needs - one answer, then numbered sources - and drops markers that point
 * at nothing (a model may invent an id or mangle one).
 *
 * It is deliberately tolerant: when the shape is unfamiliar, the text is kept as prose
 * rather than guessed at.
 */

export type AnswerPiece = { text: string } | { cite: number }

export type EvidenceItem = {
  pieces: AnswerPiece[]
  text: string
}

export type ParsedAnswer = {
  /** The answer itself: the summary paragraph, or the whole text when it has no shape. */
  body: AnswerPiece[]
  /** Cited fragments the model quoted before the summary. Empty for plain prose. */
  evidence: EvidenceItem[]
  /** The answerer saw a cut fragment, so the answer may be incomplete. */
  truncated: boolean
  /** Markers that matched no citation and were removed. */
  unresolved: number
}

const TRUNCATED = /(?:\(|\[)\s*обрезано\s*(?:\)|\])/giu
const LEADING_MARKER = /^\s*\[([^[\]]{1,90})\]\s*(?:[-–—:]\s*)?/u
// The answerer writes the marker in whatever shape it saw: `[4766b8ab]`,
// `[chunk_id: 4766b8ab]`, `[source=4766b8ab]`. The brackets are the only stable part, so
// the content is parsed rather than matched; whitespace inside them is legal.
const MARKER = /\[([^[\]]{1,90})\]/gu
const MARKER_PREFIX = /^(?:chunk[_\s-]?id|chunk|source|источник|фрагмент|документ)\s*[:=—–-]?\s*/iu
// An id is hex, but a model may swap a letter for a Cyrillic lookalike ("д92dc991").
// Any letter or digit counts; the length and the presence of a digit are the real signal.
const MARKER_ID = /^[\p{L}\p{N}][\p{L}\p{N}_-]{5,79}$/u
const ID_LIKE = /\d/

/**
 * A bracket holds a pointer when it looks like an id, or says outright that it is one.
 * `null` means "this is prose": the brackets stay, because the reader wrote them.
 */
function readMarker(raw: string): string | null {
  const text = raw.trim()
  // The whole content wins over the label: `chunk-1` is an id that happens to start with
  // the word, and eating the prefix would point at nothing.
  if (MARKER_ID.test(text) && ID_LIKE.test(text)) return text
  const stripped = text.replace(MARKER_PREFIX, '')
  // `chunk_id: abc` is internal even when the id is short or mangled: leaving it on
  // screen would show the word "chunk_id" to a reader. An empty id still counts as one,
  // so the empty marker is dropped rather than printed.
  if (stripped !== text) return stripped.trim()
  return null
}

/**
 * "Чанк" is the pipeline's word for the unit it retrieved; the interface already calls it
 * "фрагмент" (see `chunksLabel`), and the source list is numbered the same way, so
 * "Фрагмент 1" reads as a reference rather than as a leak.
 */
const CHUNK_WORD = /(^|[^а-яё])(чанк(?:ов|ам|ами|ах|а|у|ом|е|и)?)(?![а-яё])/giu
const CHUNK_FORMS: Record<string, string> = {
  '': 'фрагмент',
  а: 'фрагмента',
  у: 'фрагменту',
  ом: 'фрагментом',
  е: 'фрагменте',
  и: 'фрагменты',
  ов: 'фрагментов',
  ам: 'фрагментам',
  ами: 'фрагментами',
  ах: 'фрагментах',
}

function dejargon(text: string): string {
  return text.replace(CHUNK_WORD, (_match, before: string, word: string, offset: number) => {
    const form = CHUNK_FORMS[word.slice(4).toLocaleLowerCase('ru-RU')] ?? 'фрагмент'
    // A sentence opener keeps its capital: "Чанк содержит" -> "Фрагмент содержит".
    const startsSentence = offset === 0 || /[.!?]/.test(before)
    const capitalized = startsSentence || /^[А-ЯЁ]/.test(word)
    return before + (capitalized ? form.charAt(0).toUpperCase() + form.slice(1) : form)
  })
}

export function isTruncated(text: string): boolean {
  return new RegExp(TRUNCATED.source, TRUNCATED.flags).test(text)
}

function merge(pieces: AnswerPiece[]): AnswerPiece[] {
  const result: AnswerPiece[] = []
  for (const piece of pieces) {
    const last = result.at(-1)
    if (last && 'text' in last && 'text' in piece) last.text += piece.text
    else result.push(piece)
  }
  return result
}

/**
 * Removing a marker leaves the space that used to separate it from the punctuation:
 * "«Продавец» [chunk_id: …]." would read "«Продавец» .". A space never belongs before a
 * comma or a full stop, so the sentence is repaired after the markers are gone.
 */
function tighten(pieces: AnswerPiece[]): AnswerPiece[] {
  return pieces.map((piece) =>
    'text' in piece ? { ...piece, text: piece.text.replace(/[ \t]+([.,;:!?])/g, '$1') } : piece,
  )
}

function append(pieces: AnswerPiece[], text: string): void {
  if (!text) return
  const last = pieces.at(-1)
  if (last && 'text' in last) last.text += text
  else pieces.push({ text })
}

/** `[4766b8ab…]` becomes a numbered citation; an id that matches nothing disappears. */
function tokenize(
  text: string,
  byChunk: Map<string, number>,
): { pieces: AnswerPiece[]; unresolved: number } {
  const pieces: AnswerPiece[] = []
  let unresolved = 0
  let last = 0
  for (const match of text.matchAll(new RegExp(MARKER.source, MARKER.flags))) {
    const id = readMarker(match[1] ?? '')
    const start = match.index ?? 0
    append(pieces, text.slice(last, start))
    last = start + match[0].length
    const number = id === null ? undefined : byChunk.get(id)
    if (number !== undefined) {
      pieces.push({ cite: number })
    } else if (id !== null) {
      // A mangled or invented id: showing it would be a hash that leads nowhere. The
      // answerer usually follows it with a dash - remove that too, or the sentence starts
      // with a stray "—" once the id is gone.
      unresolved += 1
      const separator = /^[ \t]*[—–-][ \t]*/.exec(text.slice(last))
      if (separator) last += separator[0].length
      const before = text.slice(0, start)
      const after = text.slice(last, last + 1)
      if (!/\s$/.test(before) && !/^\s$/.test(after)) append(pieces, ' ')
    } else {
      // A bracketed word that is not an id - "[важно]" - is the answerer's own text.
      append(pieces, match[0])
    }
  }
  append(pieces, text.slice(last))
  return { pieces: tighten(merge(pieces)), unresolved }
}

/**
 * OCR of a Russian contract sometimes keeps the Chinese corner brackets around a role
 * name. They are the same quote, so they become «» — otherwise the page shows a glyph
 * the reader has to decode, and the space after it reads as a typo.
 */
function normalizeQuotes(text: string): string {
  return text.replace(/《/g, '«').replace(/》/g, '»')
}

function tidy(text: string): string {
  return (
    normalizeQuotes(dejargon(text))
      .replace(/\r\n?/g, '\n')
      // The answerer sometimes emits markdown emphasis; the screen shows prose, so the
      // asterisks are noise rather than formatting.
      .replace(/\*\*/g, '')
      .split('\n')
      .map((line) =>
        line
          .replace(/[ \t]+/g, ' ')
          .replace(/\s+([.,;:!?])/g, '$1')
          .trimEnd(),
      )
      .join('\n')
      .replace(/\n{3,}/g, '\n\n')
      .trim()
  )
}

export function piecesText(pieces: AnswerPiece[]): string {
  return (
    pieces
      .map((piece) => ('text' in piece ? piece.text : ''))
      .join('')
      // A citation marker is dropped here; the spaces on both sides of it must not double up.
      .replace(/[ \t]{2,}/gu, ' ')
      .trim()
  )
}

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

/**
 * The document's own name usually opens the page it was found on, and a panel that already
 * printed that name as its heading spends three lines of evidence repeating it. The name is
 * dropped only when it really opens the passage: a quote that merely mentions it keeps it.
 */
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

const SENTENCE_END = /[.!?…]/u
const CITATION_MARK = '\ue000'

function cutAt(pieces: AnswerPiece[], limit: number): AnswerPiece[] {
  const result: AnswerPiece[] = []
  let used = 0
  for (const piece of pieces) {
    if (used >= limit) break
    if ('text' in piece) {
      const room = limit - used
      if (piece.text.length <= room) {
        result.push({ text: piece.text })
        used += piece.text.length
      } else {
        result.push({ text: piece.text.slice(0, room) })
        break
      }
    } else {
      result.push(piece)
      used += 1
    }
  }
  const last = result.at(-1)
  if (last && 'text' in last) last.text = last.text.trimEnd()
  return merge(result)
}

/**
 * The answerer sometimes appends every marker it saw as one comma-separated run after
 * the final sentence. The reader already has a numbered source list, so a tail with no
 * words and at least two citations is duplication, not evidence. A single citation
 * inside a sentence - "это подтверждает документ [1]." - stays.
 */
function trimTrailingCitations(pieces: AnswerPiece[]): AnswerPiece[] {
  const flat = pieces.map((piece) => ('text' in piece ? piece.text : CITATION_MARK)).join('')
  for (const match of flat.matchAll(new RegExp(SENTENCE_END.source, 'gu'))) {
    const end = (match.index ?? 0) + 1
    const tail = flat.slice(end)
    const cites = tail.split(CITATION_MARK).length - 1
    if (cites < 2 || /[\p{L}\p{N}]/u.test(tail)) continue
    return cutAt(pieces, end)
  }
  return pieces
}

export function parseAnswer(
  text: string,
  citations: readonly { chunk_id: string }[],
): ParsedAnswer {
  const byChunk = new Map<string, number>()
  citations.forEach((citation, index) => byChunk.set(citation.chunk_id, index + 1))

  const truncated = isTruncated(text)
  const clean = text.replace(TRUNCATED, ' ')
  const evidence: EvidenceItem[] = []
  const prose: string[] = []
  let unresolved = 0

  for (const line of clean.split('\n')) {
    const marker = LEADING_MARKER.exec(line)
    // Only a pointer starts an evidence line; "[важно] ..." is prose that happens to open
    // with a bracket.
    const id = marker ? readMarker(marker[1] ?? '') : null
    if (marker && id !== null) {
      const rest = tokenize(dejargon(line.slice(marker[0].length)), byChunk)
      unresolved += rest.unresolved
      const text = piecesText(rest.pieces)
      if (text) {
        const number = byChunk.get(id)
        if (number === undefined) unresolved += 1
        const pieces =
          number === undefined ? rest.pieces : merge([{ cite: number }, ...rest.pieces])
        evidence.push({ pieces, text })
      }
      continue
    }
    prose.push(line)
  }

  const bodyText = tidy(prose.join('\n'))
  const tokenized = tokenize(bodyText, byChunk)
  unresolved += tokenized.unresolved
  const body = trimTrailingCitations(tokenized.pieces)

  return {
    body,
    evidence: dedupeEvidence(evidence),
    truncated,
    unresolved,
  }
}

function dedupeEvidence(items: EvidenceItem[]): EvidenceItem[] {
  const seen = new Set<string>()
  return items.filter((item) => {
    const key = item.text.replace(/\s+/g, ' ').toLocaleLowerCase('ru-RU')
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

/** A claim longer than this stops being a line to compare and becomes another page. */
const CLAIM_LIMIT = 240

const SENTENCE_BREAK = /[.!?…]+[»)"']?\s+/gu

/**
 * The sentence an answer used to cite each source, by the number it printed.
 *
 * A fragment on its own is checked against the reader's memory of the paragraph above, and
 * a panel two screens down asks them to hold that in their head. The claim is the other
 * half of the comparison: the reader sees what was said and what the page says, in one
 * place. Only the first citation of a source counts - that is the sentence the source was
 * fetched for; later ones repeat it.
 */
export function claimsOf(parsed: ParsedAnswer): Map<number, string> {
  const claims = new Map<number, string>()
  const blocks = [parsed.body, ...parsed.evidence.map((item) => item.pieces)]
  for (const pieces of blocks) {
    let buffer = ''
    for (const piece of pieces) {
      if ('text' in piece) {
        buffer += piece.text
        continue
      }
      if (claims.has(piece.cite)) continue
      const claim = clipClaim(lastSentence(buffer))
      if (claim) claims.set(piece.cite, claim)
    }
  }
  return claims
}

/** The sentence the marker closes, not the paragraph it sits in. */
function lastSentence(buffer: string): string {
  let start = 0
  for (const boundary of buffer.matchAll(SENTENCE_BREAK)) {
    start = (boundary.index ?? 0) + boundary[0].length
  }
  return buffer.slice(start)
}

function clipClaim(text: string): string {
  const clean = text.replace(/\s+/g, ' ').trim()
  if (clean.length > CLAIM_LIMIT) {
    const cut = clean.slice(0, CLAIM_LIMIT)
    const room = cut.lastIndexOf(' ')
    return `${(room > 40 ? cut.slice(0, room) : cut).trimEnd()}…`
  }
  // The marker swallows the full stop that closed its sentence, and a claim shown above a
  // quote without one reads as a line that was cut off.
  return /[\p{L}\p{N}»)"']$/u.test(clean) ? `${clean}.` : clean
}

/** Copy puts the answer and its sources on the clipboard, not the wire format. */
export function answerAsText(parsed: ParsedAnswer, sources: readonly string[]): string {
  const body = piecesText(parsed.body)
  if (sources.length === 0) return body
  const list = sources.map((source, index) => `${index + 1}. ${source}`).join('\n')
  return `${body}\n\nИсточники:\n${list}`
}
