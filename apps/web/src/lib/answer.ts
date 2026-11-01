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
const LEADING_MARKER = /^\s*\[([^[\]\s]{3,80})\]\s*(?:[-–—:]\s*)?/u
const ANY_MARKER = /\[([^[\]\s]{1,80})\]/gu
const ID_LIKE = /\d/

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
  for (const match of text.matchAll(new RegExp(ANY_MARKER.source, ANY_MARKER.flags))) {
    const marker = match[1] ?? ''
    const start = match.index ?? 0
    append(pieces, text.slice(last, start))
    last = start + match[0].length
    const number = byChunk.get(marker)
    if (number !== undefined) {
      pieces.push({ cite: number })
    } else if (ID_LIKE.test(marker) && marker.length >= 6) {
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
      append(pieces, match[0])
    }
  }
  append(pieces, text.slice(last))
  return { pieces: merge(pieces), unresolved }
}

function tidy(text: string): string {
  return (
    text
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
  return pieces
    .map((piece) => ('text' in piece ? piece.text : ''))
    .join('')
    .trim()
}

const HTML_BREAK = /<br\s*\/?>/giu
const HTML_TAG = /<\/?[a-z][^>]*>/giu
const ESCAPED_PAREN = /\\[()[\]]/gu
const HAS_CONTENT = /[\p{L}\p{N}]/u

/**
 * A quoted passage is OCR text too: markup that leaked into a cell, escaped brackets and
 * lines holding only punctuation are noise, not evidence. Repeated lines are collapsed
 * because OCR often reads the same running fragment twice; a word is never dropped.
 */
export function cleanSnippet(text: string): string {
  const lines: string[] = []
  for (const raw of text.replace(TRUNCATED, ' ').replace(HTML_BREAK, '\n').split('\n')) {
    const line = raw
      .replace(HTML_TAG, ' ')
      .replace(ESCAPED_PAREN, '')
      .replace(/\*\*/g, '')
      .replace(/\u00a0/g, ' ')
      .replace(/[ \t]+/g, ' ')
      .trim()
    if (!HAS_CONTENT.test(line)) continue
    if (lines.at(-1) === line) continue
    lines.push(line)
  }
  return lines.join('\n').trim()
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
    if (marker) {
      const rest = tokenize(line.slice(marker[0].length), byChunk)
      unresolved += rest.unresolved
      const text = piecesText(rest.pieces)
      if (text) {
        const number = byChunk.get(marker[1] ?? '')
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

/** Copy puts the answer and its sources on the clipboard, not the wire format. */
export function answerAsText(parsed: ParsedAnswer, sources: readonly string[]): string {
  const body = piecesText(parsed.body)
  if (sources.length === 0) return body
  const list = sources.map((source, index) => `${index + 1}. ${source}`).join('\n')
  return `${body}\n\nИсточники:\n${list}`
}
