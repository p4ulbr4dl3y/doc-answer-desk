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

export function formatDate(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('ru-RU', {
    dateStyle: 'short',
    timeStyle: 'short',
  }).format(date)
}

/** A document is its connector uri when the store knows one, and its hash otherwise. */
export function documentName(source: string, documentId: string): string {
  if (source) return source
  return `документ ${shortId(documentId)}`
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
    default:
      return state
  }
}
