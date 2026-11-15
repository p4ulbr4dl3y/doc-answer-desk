/** Presentation of ids, pages and timestamps; no data fetching and no policy. */

import type { IngestKind } from '@/api/types'

/**
 * Pages are zero-based on the wire and one-based for people, like every page number they
 * have ever seen. A chunk can span pages, so the label is a range when it does.
 */
export function pageLabel(pageFrom: number, pageTo: number): string {
  if (pageFrom === pageTo) return `стр. ${pageFrom + 1}`
  return `стр. ${pageFrom + 1}–${pageTo + 1}`
}

/**
 * The page a citation points at, or "" when the number says nothing. A one-page document
 * has no pages to choose from: "стр. 1" is the whole document, not a place in it.
 */
export function citedPageLabel(
  citation: { page_from: number; page_to: number },
  pages: number | undefined,
): string {
  if (pages !== undefined && pages <= 1 && citation.page_from === citation.page_to) return ''
  return pageLabel(citation.page_from, citation.page_to)
}

/** A page window is a range for people even when it is a single page. */
export function pagesLabel(pageFrom: number, pageTo: number): string {
  if (pageFrom === pageTo) {
    return `${pageFrom + 1} ${plural(pageFrom + 1, 'страница', 'страницы', 'страниц')}`
  }
  return `стр. ${pageFrom + 1}–${pageTo + 1}`
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('ru-RU', {
    dateStyle: 'short',
    timeStyle: 'short',
  }).format(date)
}

/** "18:42" for a message timestamp: the date is already in the dialogue header. */
export function formatTime(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('ru-RU', { timeStyle: 'short' }).format(date)
}

export function plural(count: number, one: string, few: string, many: string): string {
  const mod10 = count % 10
  const mod100 = count % 100
  if (mod10 === 1 && mod100 !== 11) return one
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few
  return many
}

export function chunksLabel(count: number): string {
  return `${count} ${plural(count, 'фрагмент', 'фрагмента', 'фрагментов')}`
}

/**
 * «24 182 знака» for a note that is longer than a note. A reader deciding whether to open
 * it is deciding about its size, so the size is printed: a disclosure that hides how much
 * it hides is a promise nobody can keep.
 */
export function charsLabel(count: number): string {
  const printed = new Intl.NumberFormat('ru-RU').format(count)
  return `${printed} ${plural(count, 'знак', 'знака', 'знаков')}`
}

export function documentsLabel(count: number): string {
  return `${count} ${plural(count, 'документ', 'документа', 'документов')}`
}

/**
 * «2 569 страниц» for the corpus. Only true when every document is listed: a partial page
 * says nothing about the sizes it did not see, so it returns null rather than a guess.
 */
export function corpusPages(
  documents: readonly { page_from: number; page_to: number }[] | undefined,
  total: number | undefined,
): string | null {
  if (!documents || documents.length !== total) return null
  const count = documents.reduce((sum, doc) => sum + (doc.page_to - doc.page_from + 1), 0)
  return count > 0 ? `${count} ${plural(count, 'страница', 'страницы', 'страниц')}` : null
}

/** «по 1 документу», «по 3 документам»: the preposition governs the dative, not the nominative. */
export function documentsDative(count: number): string {
  return `${count} ${plural(count, 'документу', 'документам', 'документам')}`
}

export function jobStateLabel(state: string): string {
  switch (state) {
    case 'queued':
      return 'в очереди'
    case 'running':
      return 'идёт'
    case 'done':
      return 'готово'
    case 'partial':
      return 'частично'
    case 'failed':
      return 'ошибка'
    case 'cancelled':
      return 'отменено'
    default:
      return state
  }
}

/** A failed file needs an action, not the plugin's exception text. */
export const JOB_FAILURE = 'Не удалось обработать. Попробуйте ещё раз.'

/**
 * What the failure means for the reader, when the pipeline says which kind it was.
 *
 * The job carries the plugin's own exception (`TransientError: OCR server unreachable …`),
 * which is the wrong words for someone holding a scan: whether pressing "повторить" can
 * possibly help is the only thing they need. The class prefix is the one part of that text
 * that is a contract — the rest is a plugin's prose; the raw line stays in the details,
 * where a machine message belongs.
 */
export function jobFailure(error: string | undefined): string {
  const kind = (error ?? '').split(':', 1)[0]?.trim()
  switch (kind) {
    case 'TransientError':
      return 'Сервис распознавания не ответил. Повторите позже.'
    case 'PermanentError':
      return 'Этот файл не удалось обработать — повтор не поможет.'
    default:
      return JOB_FAILURE
  }
}

/**
 * What the pipeline is doing, in the words of someone waiting for a document. The tokens
 * are internal (`ocr`, `chunking`, `embedding`); a stage the screen does not know stays
 * hidden behind a neutral word instead of leaking its name.
 */
export function jobStageLabel(stage: string | undefined): string {
  switch (stage) {
    case 'ocr':
      return 'Распознавание текста'
    case 'chunking':
      return 'Разбиение на части'
    case 'contextualizer':
    case 'embedding':
      // Two pipeline steps, one thing a person is waiting for: the document is being
      // prepared for search.
      return 'Подготовка к поиску'
    case 'indexing':
      return 'Сохранение'
    case '':
    case undefined:
      return ''
    default:
      return 'В работе'
  }
}

/** The last path component: a file name is data, not a name to prettify. */
export function fileName(source: string): string {
  return (source.split(/[\\/]/).pop() ?? source).trim()
}

/**
 * The content hash our ingest appends to every stored name: `-2bbc1a2a`, `_e408e9e9e2`.
 * It is an address inside our storage, not part of the document's name, and a reader has
 * no use for it — the full recorded name stays available where it matters.
 */
const INGEST_HASH = /(?:^|[-_])([0-9a-f]{8,16})$/

/** A run of eight digits that is a real calendar date, not a hash. `01122025` is a date. */
function looksLikeDate(run: string): boolean {
  if (!/^\d{8}$/.test(run)) return false
  const valid = (day: number, month: number, year: number) =>
    day >= 1 && day <= 31 && month >= 1 && month <= 12 && year >= 1900 && year <= 2199
  return (
    valid(+run.slice(0, 2), +run.slice(2, 4), +run.slice(4)) ||
    valid(+run.slice(6, 8), +run.slice(4, 6), +run.slice(0, 4))
  )
}

/** A name without the hashes the ingest appended, extension kept. */
function withoutHash(name: string): string {
  const dot = name.lastIndexOf('.')
  const ext = dot > 0 ? name.slice(dot) : ''
  let stem = dot > 0 ? name.slice(0, dot) : name
  // Two hashes can stack (`Constitution_e408e9e9e2-7d71dc6d`): strip until nothing moves.
  for (let previous = ''; previous !== stem;) {
    previous = stem
    const found = INGEST_HASH.exec(stem)
    if (!found || found.index === 0 || looksLikeDate(found[1] ?? '')) break
    stem = stem.slice(0, found.index)
  }
  return stem + ext
}

/**
 * A connector stores its files as `pipeline__host__name-hash.pdf`: the file is the last
 * segment, and only that segment tells one document from another when titles collide.
 */
export function fileLabel(source: string): string {
  const raw = withoutHash(fileName(source).split('__').at(-1)?.trim() || source)
  const doc = /^([a-f0-9]{8,})-doc$/i.exec(raw)
  return doc && doc[1] ? `Документ ${doc[1].slice(0, 8)}` : raw
}

/**
 * The name a document is printed under: the one the server decided.
 *
 * The precedence used to be written here, and the corpus cursor and the CLI each carried a
 * copy that disagreed, so one document had two names. The rule is now
 * `ocrrag_core.titles.document_display_name`, and it travels as `display_name`. This
 * function prints that value and nothing else: a payload without one gets the honest
 * "Документ без названия" rather than a name the browser invented from a slug or a hash
 * (ADR-0032).
 */
export function documentName(doc: { display_name?: string | undefined }): string {
  return doc.display_name?.trim() || 'Документ без названия'
}

/**
 * Names that two documents share. A row prints the file it came from only then: where a
 * name is unique, the source is the ingest's key repeated under a name that already said
 * it, and "ПРИКАЗЫВАЮ:" six times tells a reader nothing about which one they want.
 */
export function collidingNames(names: readonly string[]): ReadonlySet<string> {
  const counts = new Map<string, number>()
  for (const name of names) counts.set(name, (counts.get(name) ?? 0) + 1)
  return new Set([...counts].filter(([, count]) => count > 1).map(([name]) => name))
}

/** One lookup for screens that render citations by document id. */
/** How much of the shared part survives: the tail of its last word, and no more. */
const SHARED_CONTEXT = 4
/** Below this many shared characters the shared part is not what makes a file unreadable. */
const SHARED_MIN = 6
/** And below this much saved room, a leading `…` costs more than it buys. */
const SAVED_MIN = 6

/** Where a file name separates its parts: the tail after the last one is worth keeping. */
const SEPARATORS = ['-', '_', ' ', '/', '.'] as const

/**
 * What the eye needs from a file name that six identical titles share: the part that differs.
 *
 * Six rows called "ПРИКАЗЫВАЮ:" can only be told apart by `prikaz-41.pdf` and `prikaz-42.pdf`,
 * and the segment they share is printed — and truncated — six times. Dropping it leaves
 * `…41.pdf` and `…42.pdf`: the one character that answers the choice, in the width of a word.
 * The rest of the name is untouched, and a label with nothing shared with its twins comes back
 * as it went in.
 */
export function elideShared(labels: readonly string[]): Map<string, string> {
  const shown = new Map(labels.map((label) => [label, label]))
  const unique = [...shown.keys()]
  const first = unique[0]
  if (unique.length < 2 || first === undefined) return shown

  const shortest = Math.min(...unique.map((label) => label.length))
  let prefix = 0
  while (prefix < shortest && unique.every((label) => label[prefix] === first[prefix])) prefix += 1
  let suffix = 0
  while (
    suffix < shortest - prefix &&
    unique.every((label) => label[label.length - 1 - suffix] === first[first.length - 1 - suffix])
  ) {
    suffix += 1
  }
  if (prefix + suffix < SHARED_MIN) return shown

  // The tail of the shared part after its last separator: `prikaz-4` keeps its `4`, because
  // `…41.pdf` still reads as the number a person is looking for. When the shared part *ends*
  // at a separator there is no such tail, and a fragment of the previous word would only
  // invent one (`…ort-6mnth-2026.pdf`).
  const shared = first.slice(0, prefix)
  const cut = Math.max(...SEPARATORS.map((mark) => shared.lastIndexOf(mark)))
  const context = shared.slice(cut + 1).slice(-SHARED_CONTEXT)
  const keep = first.slice(first.length - suffix)

  for (const label of unique) {
    const differ = label.slice(prefix, label.length - suffix)
    const candidate = `…${context}${differ}${keep}`
    // Eliding has to buy room worth a leading `…`: three characters of a forty-character
    // name are not worth saying "part of this name is elsewhere".
    if (label.length - candidate.length >= SAVED_MIN) shown.set(label, candidate)
  }
  return shown
}

/**
 * What to print as the second line of each row: the label, minus the part it shares with the
 * rows that carry the same name. A list is the only place that sees both twins, so it is the
 * only place that can decide what distinguishes them — the picker, the corpus table and the
 * palette all ask this one question.
 */
export function elideUnderNames(
  rows: readonly { id: string; name: string; label: string }[],
): Map<string, string> {
  const groups = new Map<string, { id: string; label: string }[]>()
  for (const row of rows) {
    const group = groups.get(row.name) ?? []
    group.push({ id: row.id, label: row.label })
    groups.set(row.name, group)
  }
  const shown = new Map<string, string>()
  for (const group of groups.values()) {
    const elided = elideShared(group.map((row) => row.label))
    for (const row of group) shown.set(row.id, elided.get(row.label) ?? row.label)
  }
  return shown
}

/**
 * One row of a document list: what it is called, and the file it came from. The picker, the
 * chips and the rows the index answers with share the shape, so a document is named the same
 * everywhere it appears.
 */
export type DocumentOption = {
  id: string
  name: string
  /**
   * The file the document came from. Printed when two documents share a name — six rows
   * called "ПРИКАЗЫВАЮ:" — and when the file is the line the query found.
   */
  meta?: string
}

/**
 * An indexed document as a list row. The name is the one the rest of the app uses
 * (`documentName`), and the file is the ingest key without its folder and hash, so a row
 * never shows a path where a file name belongs.
 */
export function documentOption(doc: {
  document_id: string
  display_name?: string | undefined
  source_name?: string | undefined
  source?: string | undefined
}): DocumentOption {
  return {
    id: doc.document_id,
    name: documentName(doc),
    meta: fileLabel(doc.source_name || doc.source || '') || undefined,
  }
}

export function documentNames(
  documents: readonly {
    document_id: string
    display_name?: string | undefined
    title?: string | undefined
    source_name?: string | undefined
    source?: string | undefined
  }[],
): Map<string, string> {
  return new Map(documents.map((doc) => [doc.document_id, documentName(doc)]))
}

/**
 * How one connector entry is named: the stored title when the index has one, else the
 * file name. The uri is an address and stays visible as one, but it is not a name.
 */
export function sourceLabel(source: { uri: string; title?: string | undefined }): string {
  return source.title?.trim() || fileName(source.uri) || source.uri
}

const BYTE_UNITS = ['Б', 'КБ', 'МБ', 'ГБ'] as const

/**
 * Human bytes, or "" when the size is unknown. A zero is the wire's "the connector did
 * not say", not an empty file, so it must not render as "0 Б".
 */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return ''
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < BYTE_UNITS.length - 1) {
    value /= 1024
    unit += 1
  }
  const rounded = unit === 0 ? Math.round(value) : Math.round(value * 10) / 10
  const text = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 }).format(rounded)
  return `${text} ${BYTE_UNITS[unit]}`
}

/** The day as words: "1 сентября", and the year only when it is not this one. */
export function formatDay(date: Date, now = new Date()): string {
  return new Intl.DateTimeFormat('ru-RU', {
    day: 'numeric',
    month: 'long',
    ...(date.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
  }).format(date)
}

/**
 * Whole days from one moment to another, counted from midnight: 23:50 yesterday is one
 * day ago, not two hours ago. Everything that says "сегодня"/"вчера"/"N дней назад"
 * asks this, so the answer cannot differ between two screens.
 */
export function daysBetween(from: Date, to: Date): number {
  const midnight = (moment: Date) =>
    new Date(moment.getFullYear(), moment.getMonth(), moment.getDate()).getTime()
  return Math.round((midnight(to) - midnight(from)) / 86_400_000)
}

/**
 * When something happened, placed in time: a clock alone cannot date a row, and a history
 * lives for weeks. "сегодня"/"вчера" spare the reader of today's work the arithmetic; the
 * year appears only when it is not this one.
 */
export function formatWhen(value: string | null | undefined, now = new Date()): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const clock = new Intl.DateTimeFormat('ru-RU', { timeStyle: 'short' }).format(date)
  const days = daysBetween(date, now)
  if (days === 0) return `сегодня, ${clock}`
  if (days === 1) return `вчера, ${clock}`
  return `${formatDay(date, now)}, ${clock}`
}

/**
 * An end time that stays honest across midnight: the clock alone when the job started and
 * finished on one day, the date too when it did not.
 */
export function formatMoment(
  started: string | null | undefined,
  ended: string | null | undefined,
): string {
  if (!ended) return ''
  const end = new Date(ended)
  if (Number.isNaN(end.getTime())) return ''
  const start = started ? new Date(started) : null
  const sameDay =
    start !== null &&
    !Number.isNaN(start.getTime()) &&
    start.getFullYear() === end.getFullYear() &&
    start.getMonth() === end.getMonth() &&
    start.getDate() === end.getDate()
  return sameDay ? formatTime(ended) : formatDate(ended)
}

/**
 * How long a job took. The details say when it started and when it ended, which leaves the
 * subtraction to the reader; the interesting number is the answer, not the two ends.
 */
export function formatDuration(
  started: string | null | undefined,
  ended: string | null | undefined,
): string {
  if (!started || !ended) return ''
  const start = new Date(started).getTime()
  const end = new Date(ended).getTime()
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return ''
  const seconds = Math.round((end - start) / 1000)
  if (seconds < 60) return `${seconds} с`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) {
    const rest = seconds % 60
    return rest === 0 ? `${minutes} мин` : `${minutes} мин ${rest} с`
  }
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest === 0 ? `${hours} ч` : `${hours} ч ${rest} мин`
}

/**
 * What a finished job left in the index. "готово" repeated down a column says nothing;
 * the reader's question after a job ends is what came out of it.
 */
export function jobResultLabel(job: {
  documents: readonly { pages: number; chunks: number }[]
}): string {
  const documents = job.documents
  if (documents.length === 0) return ''
  const chunks = documents.reduce((sum, report) => sum + report.chunks, 0)
  if (documents.length > 1)
    return [documentsLabel(documents.length), chunksLabel(chunks)].join(' · ')
  const pages = documents[0]?.pages ?? 0
  // `стр. 1–14` rather than "14 страниц": the corpus rows label a document the same way.
  return [pages > 0 ? pageLabel(0, pages - 1) : '', chunks > 0 ? chunksLabel(chunks) : '']
    .filter(Boolean)
    .join(' · ')
}

/**
 * The file a job works on, as a key: the connector's folder, host and ingest hash are an
 * address, so one file must read the same here and in the corpus list.
 */
function jobNames(job: { targets: readonly string[] }): string[] {
  return job.targets.map(fileLabel).filter(Boolean)
}

/**
 * What a job was asked to do, in words. `kind` and `targets` are data; the sentence is the
 * client's, so the same job can be named differently without a wire change.
 */
export function jobGoalLabel(job: { kind: IngestKind; targets: readonly string[] }): string {
  const names = jobNames(job)
  switch (job.kind) {
    case 'upload':
      return names.length > 1 ? `${names.length} файлов` : (names[0] ?? 'Загрузка документа')
    case 'paths':
      if (names.length === 1) return `Файлы: ${names[0]}`
      return names.length === 0
        ? 'Файлы на устройстве'
        : `Файлы: ${names.length} ${plural(names.length, 'файл', 'файла', 'файлов')}`
    case 'sources':
      if (names.length === 1) return `Источник: ${names[0]}`
      return names.length === 0
        ? 'Источник: все файлы'
        : `Источник: ${names.length} ${plural(names.length, 'файл', 'файла', 'файлов')}`
    case 'corpus':
      return 'Все документы'
    case 'batch':
      return `Операция с документами: ${names.length}`
    case 'reread':
      return names[0] ? `Распознать заново: ${names[0]}` : 'Распознать заново документ'
  }
}

/**
 * The same job where the row already says where it came from: a list of rows all labelled
 * "Загрузка:" leaves the name less room and repeats the section's own title.
 */
export function jobNameLabel(job: { kind: IngestKind; targets: readonly string[] }): string {
  const names = jobNames(job)
  const only = names[0]
  const many = (count: number) => `${count} ${plural(count, 'файл', 'файла', 'файлов')}`
  const manyDocs = (count: number) =>
    `${count} ${plural(count, 'документ', 'документа', 'документов')}`
  switch (job.kind) {
    case 'upload':
      return names.length > 1 ? many(names.length) : (only ?? 'Документ с устройства')
    case 'paths':
      if (only) return names.length === 1 ? only : many(names.length)
      return 'Файлы на устройстве'
    case 'sources':
      if (only) return names.length === 1 ? only : many(names.length)
      return 'Все файлы из папки'
    case 'corpus':
      return 'Все документы'
    case 'batch':
      return names.length > 1 ? manyDocs(names.length) : (only ?? 'Документ')
    case 'reread':
      // The row's own title already says what is happening; here the name is enough.
      return only ?? 'Документ'
  }
}
