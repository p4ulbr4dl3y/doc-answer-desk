/**
 * The Quality Service's words: a ticket number, a status, and the names around a ticket.
 *
 * Three surfaces say these things — the dialogue's escalation block, the desk's queue and
 * the desk's inspector — and each of them said «№СК-0003» in its own way: one printed the
 * number twice (a badge and a sentence), one wrote a bare `№` in front of the number the
 * server already numbers. A number is data, so it lives in mono and in one place
 * (`lib/format`), and the words that carry it are written once, here.
 */

import { documentName, plural } from './format'

/** The ticket's own number, with the one sign that says it is one: `№СК-0003`. */
export function ticketNumberLabel(number: string): string {
  const value = number.trim()
  if (!value) return ''
  return value.startsWith('№') ? value : `№${value}`
}

/** Where a ticket stands, in the words the desk's filters use. */
export function ticketStatusLabel(status: 'open' | 'resolved'): string {
  return status === 'resolved' ? 'В базе знаний' : 'Ожидает ответа'
}

/** «3 обращения»: a count and its noun, for a line that counts tickets. */
export function ticketsLabel(count: number): string {
  return `${count} ${plural(count, 'обращение', 'обращения', 'обращений')}`
}

/** What separates a regulation's name from the ruling's own address in the ingest title. */
const RULING_TAIL = ' — '

/**
 * The name of the regulation a published ruling explains.
 *
 * The ingest names a ruling `<regulation> — Разъяснение №СК-0003`, so the part before the
 * dash is the regulation and the tail is the ticket's own address. A sentence that already
 * printed the ticket does not need it again; without the tail the name is the one thing a
 * reader calls the document.
 *
 * The tail is cut only when it really is the tail: a document whose name happens to contain
 * a dash — «Проектная деятельность Дирекции ИБ — приложение 2» — keeps its name, because
 * the test for a ruling title is the word «Разъяснение» after the last dash, not the dash.
 */
export function regulationName(displayName: string | undefined): string {
  const name = documentName({ display_name: displayName })
  const cut = name.lastIndexOf(RULING_TAIL)
  if (cut <= 0) return name
  const tail = name.slice(cut + RULING_TAIL.length)
  return tail.startsWith('Разъяснение') ? name.slice(0, cut) : name
}

/** The published rulings, and the regulations they explain, kept apart for one picker. */
export function isRuling(document: { attrs?: Record<string, string> | undefined }): boolean {
  return document.attrs?.kind === 'quality_ruling'
}
