/**
 * Route search params, parsed once at the URL boundary.
 *
 * TanStack Router hands `validateSearch` a `Record<string, unknown>` because a URL is
 * text. Screens must never parse it again: a bad `?page_from=abc` becomes "no window",
 * not `NaN` deep inside a request.
 */

export const CORPUS_PAGE_SIZE = 50
export const MAX_PAGE_SIZE = 200

type Raw = Record<string, unknown>

export type CorpusSearch = {
  after?: string
  limit: number
  /** Category key from the connector name, for a filtered view. */
  cat?: string
}

export type DocumentSearch = {
  page_from?: number
  page_to?: number
  chunk?: string
}

export type QueueSearch = {
  job?: string
}

/** Search params may arrive as `?x=1&x=2`; the first value wins. */
function first(value: unknown): unknown {
  return Array.isArray(value) ? value[0] : value
}

export function cursorValue(value: unknown): string | undefined {
  const raw = first(value)
  if (typeof raw !== 'string') return undefined
  const trimmed = raw.trim()
  return trimmed ? trimmed : undefined
}

export function intValue(
  value: unknown,
  range: { min?: number; max?: number } = {},
): number | undefined {
  const raw = first(value)
  const text = typeof raw === 'number' ? String(raw) : typeof raw === 'string' ? raw.trim() : ''
  if (!/^\d+$/.test(text)) return undefined
  const parsed = Number(text)
  if (!Number.isSafeInteger(parsed)) return undefined
  if (range.min !== undefined && parsed < range.min) return undefined
  if (range.max !== undefined && parsed > range.max) return undefined
  return parsed
}

export function limitValue(value: unknown): number {
  return intValue(value, { min: 1, max: MAX_PAGE_SIZE }) ?? CORPUS_PAGE_SIZE
}

export function corpusSearch(raw: Raw): CorpusSearch {
  const search: CorpusSearch = { limit: limitValue(raw.limit) }
  const after = cursorValue(raw.after)
  if (after) search.after = after
  const cat = cursorValue(raw.cat)
  if (cat) search.cat = cat
  return search
}

/**
 * A document window is zero-based on the wire and half-open in intent. One bound without
 * the other is still a window, so it collapses to that page; reversed bounds are swapped,
 * because a reader should not have to care which field they typed first.
 */
export function documentSearch(raw: Raw): DocumentSearch {
  const search: DocumentSearch = {}
  const from = intValue(raw.page_from)
  const to = intValue(raw.page_to)
  if (from !== undefined || to !== undefined) {
    const start = from ?? to ?? 0
    const end = to ?? from ?? 0
    search.page_from = Math.min(start, end)
    search.page_to = Math.max(start, end)
  }
  const chunk = cursorValue(raw.chunk)
  if (chunk) search.chunk = chunk
  return search
}

export function queueSearch(raw: Raw): QueueSearch {
  const job = cursorValue(raw.job)
  return job ? { job } : {}
}
