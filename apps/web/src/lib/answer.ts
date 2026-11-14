/**
 * The answer as a person reads it.
 *
 * The server sends two things: `text`, which is the log — prose with `[chunk_id]` addresses,
 * for the CLI and the evaluation harness — and `body`, the same answer already laid out:
 * prose, then a citation number, then prose (ADR-0078). This module lays out `body` and
 * decides nothing about evidence. A dialogue recorded before the field existed goes through
 * `legacyAnswer`, the one place left that understands a marker.
 */

/** A part of the answer as the server laid it out (ADR-0078). */
export type AnswerBodyPart = { kind: 'text'; text: string } | { kind: 'citation'; number: number }

/** One part of the answer on screen; the same shape under the name the components use. */
export type AnswerPiece = { text: string } | { cite: number }

export type ParsedAnswer = {
  /** The answer itself, in the order the server laid it out. */
  body: AnswerPiece[]
  /** Numbers the server sent that no citation in this answer can open. */
  unresolved: number
}

/**
 * The answer as the server laid it out: prose, then a number, then prose.
 *
 * Nothing here decides which marker is real. `body` only ever contains numbers the server
 * resolved against fragments the model was shown, so an invented hash never reaches a
 * screen. What is left is quoting: the corner brackets OCR keeps around a role name, the
 * markdown emphasis a model slips into prose.
 */
export function layoutAnswer(
  body: readonly AnswerBodyPart[],
  citations: readonly { chunk_id: string }[],
): ParsedAnswer {
  const pieces: AnswerPiece[] = []
  let unresolved = 0
  for (const part of body) {
    if (part.kind === 'citation') {
      // A number past the list the caller received cannot be opened, so it is not drawn:
      // `max_citations` can trim the tuple independently of the body.
      if (part.number >= 1 && part.number <= citations.length) pieces.push({ cite: part.number })
      else unresolved += 1
      continue
    }
    const text = tidyProse(part.text)
    if (!text) continue
    const last = pieces.at(-1)
    // Two text parts in a row only happen where a number was not drawn: the server lays the
    // answer out as prose, number, prose. The hole must not double the sentence's own mark.
    if (last && 'text' in last) last.text = acrossDroppedCitation(last.text, text)
    else pieces.push({ text })
  }
  return { body: trimAnswer(pieces), unresolved }
}

/**
 * Prose as the screen shows it: the same words, no markdown emphasis, no doubled spaces.
 *
 * Trailing spaces are kept on purpose: a part usually ends right before a citation number,
 * and trimming it would print "рублей[1]" instead of "рублей [1]".
 */
function tidyProse(text: string): string {
  return normalizeQuotes(text)
    .replace(/\*\*/g, '')
    .split('\n')
    .map((line) =>
      line
        .replace(/[ \t]+/g, ' ')
        .replace(/\s+([.,;:!?])/g, '$1')
        .trimStart(),
    )
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
}

/** The whole answer, edges trimmed: only the outermost whitespace is never meaningful. */
function trimAnswer(pieces: AnswerPiece[]): AnswerPiece[] {
  const first = pieces.at(0)
  if (first && 'text' in first) first.text = first.text.trimStart()
  const last = pieces.at(-1)
  if (last && 'text' in last) last.text = last.text.trimEnd()
  return pieces.filter((piece) => !('text' in piece) || piece.text !== '')
}

// The marks that can end a sentence or a clause: two of the same in a row is never how prose
// was written, it is where a marker stood and was taken out.
const SENTENCE_MARKS = '.,;:!?…'

/**
 * Prose on the two sides of a citation the screen does not draw.
 *
 * Removing a marker puts its neighbours in each other's place, and a full stop written on
 * both sides of it — «…2024 г.[deadbeef12].» — used to reach the page as «…2024 г..». A
 * sentence ends once, so where a mark is repeated across the hole the right-hand copy goes
 * with the marker.
 */
function acrossDroppedCitation(left: string, right: string): string {
  const tail = left.replace(/[ \t]+$/u, '')
  const mark = tail.at(-1)
  if (mark && SENTENCE_MARKS.includes(mark) && right.startsWith(mark)) return tail + right.slice(1)
  return left + right
}

/**
 * An answer recorded before ADR-0078: `text` with `[chunk_id]` markers and no `body`.
 *
 * The one compatibility branch in the client, and deliberately the only place that still
 * understands a marker: split the prose at bracketed ids, keep the ones the server resolved,
 * drop the rest. It exists so old dialogues read; nothing new is written this way.
 */
export function legacyAnswer(
  text: string,
  citations: readonly { chunk_id: string }[],
): ParsedAnswer {
  const byChunk = new Map<string, number>()
  citations.forEach((citation, index) => byChunk.set(citation.chunk_id, index + 1))
  const pieces: AnswerPiece[] = []
  // Prose is accumulated rather than pushed per marker: a marker the server dropped leaves
  // its sentence in place, and flushing at every marker would lose the words after it.
  let prose = ''
  let unresolved = 0
  let position = 0
  // A marker that resolved to nothing just went past: the prose on both sides of it is one
  // sentence now, and the screen owns the repair here — it is the side doing the removal.
  let dropped = false
  const append = (chunk: string) => {
    if (!chunk) return
    prose = dropped ? acrossDroppedCitation(prose, chunk) : prose + chunk
    dropped = false
  }
  for (const match of text.matchAll(LEGACY_MARKER)) {
    const at = match.index ?? 0
    append(text.slice(position, at))
    position = at + match[0].length
    const number = byChunk.get((match[1] ?? '').trim())
    if (number === undefined) {
      unresolved += 1
      dropped = true
      continue
    }
    const before = tidyProse(prose)
    if (before) pieces.push({ text: before })
    pieces.push({ cite: number })
    prose = ''
  }
  append(text.slice(position))
  const tail = tidyProse(prose)
  if (tail) pieces.push({ text: tail })
  return { body: trimAnswer(pieces), unresolved }
}

const LEGACY_MARKER = /\[([^[\]\s]{1,90})\]/gu // boundary-allow: WB01 ADR-0078; boundary-allow: WB05 ADR-0078

/**
 * The Chinese corner brackets OCR keeps around a role name are the same quote as «», so the
 * screen shows «» — otherwise a reader decodes a glyph and reads the space after it as a typo.
 */
function normalizeQuotes(text: string): string {
  return text.replace(/《/g, '«').replace(/》/g, '»')
}

export function piecesText(pieces: AnswerPiece[]): string {
  return (
    pieces
      .map((piece) => ('text' in piece ? piece.text : ''))
      .join('')
      // A citation marker is dropped here, and the space that separated it from the sentence
      // has nothing left to separate: «…за расчётным .» is not how the sentence was written.
      // Punctuation is pulled back onto the word it ends, before the doubled spaces collapse.
      .replace(/[ \t]+(?=[.,;:!?…])/gu, '')
      .replace(/[ \t]{2,}/gu, ' ')
      .trim()
  )
}

/** Copy puts the answer and its sources on the clipboard, not the wire format. */
export function answerAsText(parsed: ParsedAnswer, sources: readonly string[]): string {
  const body = piecesText(parsed.body)
  if (sources.length === 0) return body
  const list = sources.map((source, index) => `${index + 1}. ${source}`).join('\n')
  return `${body}\n\nИсточники:\n${list}`
}
