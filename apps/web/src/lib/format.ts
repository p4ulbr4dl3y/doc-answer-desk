/** Presentation of ids, pages and timestamps; no data fetching and no policy. */

export function shortId(id: string, head = 8): string {
  return id.length <= head ? id : `${id.slice(0, head)}…`
}

/**
 * Pages are zero-based on the wire and one-based for people, like every page number they
 * have ever seen. A chunk can span pages, so the label is a range when it does.
 */
export function pageLabel(pageFrom: number, pageTo: number): string {
  if (pageFrom === pageTo) return `стр. ${pageFrom + 1}`
  return `стр. ${pageFrom + 1}–${pageTo + 1}`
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

export function jobStateLabel(state: string): string {
  switch (state) {
    case 'queued':
      return 'в очереди'
    case 'running':
      return 'идёт'
    case 'done':
      return 'готово'
    case 'failed':
      return 'ошибка'
    case 'cancelled':
      return 'отменено'
    default:
      return state
  }
}

/** The last path component: a file name is data, not a name to prettify. */
export function fileName(source: string): string {
  return (source.split(/[\\/]/).pop() ?? source).trim()
}

/**
 * How a document is named on screen: its own title when the OCR found one, else the source
 * name the ingest recorded, else an honest "Документ <id>". A client must not invent a name
 * from a slug, a hash or the first line of text (ADR-0032).
 */
export function documentName(doc: {
  document_id: string
  title?: string | undefined
  source_name?: string | undefined
  source?: string | undefined
}): string {
  return (
    doc.title ||
    fileName(doc.source_name ?? '') ||
    fileName(doc.source ?? '') ||
    `Документ ${shortId(doc.document_id)}`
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
