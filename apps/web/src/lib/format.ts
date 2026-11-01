/** Presentation of ids, pages and timestamps; no data fetching and no policy. */

import type { JobKind } from '@/api/types'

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

export function documentsLabel(count: number): string {
  return `${count} ${plural(count, 'документ', 'документа', 'документов')}`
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
 * How a document is named on screen: its own title when the OCR found one, else the source
 * name the ingest recorded, else an honest "Документ без названия". A client must not
 * invent a name from a slug, a hash or the first line of text (ADR-0032).
 */
export function documentName(doc: {
  document_id: string
  title?: string | undefined
  heading?: string | undefined
  source_name?: string | undefined
  source?: string | undefined
}): string {
  return (
    doc.title ||
    doc.heading ||
    fileName(doc.source_name ?? '') ||
    fileName(doc.source ?? '') ||
    'Документ без названия'
  )
}

/** One lookup for screens that render citations by document id. */
export function documentNames(
  documents: readonly {
    document_id: string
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

/**
 * What a job was asked to do, in words. `kind` and `targets` are data; the sentence is the
 * client's, so the same job can be named differently without a wire change.
 */
export function jobGoalLabel(job: { kind: JobKind; targets: readonly string[] }): string {
  const names = job.targets.map(fileName).filter(Boolean)
  switch (job.kind) {
    case 'upload':
      return names[0] ? `Загрузка: ${names[0]}` : 'Загрузка документа'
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
  }
}
