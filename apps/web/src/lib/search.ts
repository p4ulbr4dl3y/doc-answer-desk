/**
 * Route search params, parsed once at the URL boundary.
 *
 * TanStack Router hands `validateSearch` a `Record<string, unknown>` because a URL is
 * text. Screens must never parse it again: a bad `?page_from=abc` becomes "no window",
 * not `NaN` deep inside a request.
 */

import { ORIGINS, parseTag } from '@/lib/corpus'
import type { Origin } from '@/lib/corpus'
import { BOUNDS } from '@/lib/wire'
import { listValue } from './search-params'
export { stringifySearch } from './search-params'

/**
 * One request, one corpus, in the normal case: a few hundred documents is a page a browser
 * draws without complaint, and a list that is fully loaded can state its size honestly
 * ("100 документов · 4 380 страниц"). Pagination is for the corpus that outgrows this.
 */
export const CORPUS_PAGE_SIZE = BOUNDS.maxPageSize
export const MAX_PAGE_SIZE = BOUNDS.maxPageSize

/**
 * The bounds the API enforces, read from the module generated off `services.policy`.
 *
 * These were five hand-written numbers above a comment saying they matched the API — which
 * is a copy with a promise attached, and a promise is not a gate. A change on the server now
 * changes `wire.ts`, and `make ui-check` fails until this file is regenerated.
 */
export const DEFAULT_SEARCH_K = BOUNDS.defaultSearchK
export const MIN_SEARCH_K = BOUNDS.minSearchK
export const MAX_SEARCH_K = BOUNDS.maxSearchK
export const MAX_SEARCH_CANDIDATES = BOUNDS.maxSearchCandidates

type Raw = Record<string, unknown>

/**
 * The orderings a reader can pick, in the order the control lists them (ADR-0095).
 *
 * `added` is the one order a search box and a tag cannot reproduce, and the one a rename
 * does not disturb, so it is the default. `title` stays for the audit: twins and a series
 * stand next to each other. The wire also accepts `id`, `pages` and `chunks`; none answers
 * a question this list is asked - the page count is printed in every row already - so a
 * link that still names one opens the default order.
 */
export const CORPUS_SORTS = ['added', 'title'] as const

export type CorpusSortOption = (typeof CORPUS_SORTS)[number]

export const DEFAULT_CORPUS_SORT: CorpusSortOption = 'added'

export type CorpusSearch = {
  limit: number
  /** Substring filter on document title or source file name. */
  q?: string
  /** Omitted means the default order, so a plain `/corpus` stays canonical. */
  sort?: CorpusSortOption
  /** `upload`, `connector`, `path`: how bytes entered the index. */
  origins?: string[]
  /** Tag chips, encoded as `key=value` (see `lib/corpus.ts`). */
  tags?: string[]
}

export type DocumentSearch = {
  page_from?: number
  page_to?: number
  /** Omitted means `text`, so canonical and cited links carry no mode noise. */
  view?: 'scan' | 'split'
  /**
   * The blocks the citation that opened this page was built from. A page is where the
   * evidence is; the blocks are what it is, so the reader lands on the passage instead of
   * hunting for it in the middle of a page. Absent for a link that names none.
   */
  blocks?: string[]
}

export type QueueSearch = {
  job?: string
}

/** A retrieval request is a link: the same search can be sent to a colleague. */
export type SearchSearch = {
  q?: string
  k?: number
  candidates?: number
  max_per_document?: number
  docs?: string[]
}

/** The landing screen's draft question, carried over from search. */
export type ChatSearch = {
  q?: string
  docs?: string[]
  k?: number
  candidates?: number
  max_per_document?: number
  /** `false` asks over the whole corpus while keeping the documents visible as context. */
  strict?: boolean
  /**
   * Deep search on refusal. Absent means off: the second pass costs a model loop on
   * questions that were correctly refused, so it is asked for, not assumed. It travels in
   * the link because the door that turns it on re-asks the same question, and a reader who
   * reloads the page is still in the turn they chose.
   */
  escalation?: 'auto'
  /** Reasoning / thinking mode for the answerer. */
  thinking?: 'auto' | 'on' | 'off'
  /** Citations opened in the verification dock, in tab order. */
  open?: string[]
  /** Which of the open citations is on screen. */
  tab?: string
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
  const q = cursorValue(raw.q)
  if (q) search.q = q
  else if (raw.q !== undefined) search.q = undefined
  const sort = first(raw.sort)
  if (typeof sort === 'string' && CORPUS_SORTS.includes(sort as CorpusSortOption)) {
    search.sort = sort as CorpusSortOption
  } else if (sort !== undefined) {
    // Leaving the key out is not enough: the router lays this result over the raw address,
    // so an order the screen no longer offers - an old `?sort=pages` link - would still
    // reach the request. Naming it `undefined` is what takes it out (ADR-0095).
    search.sort = undefined
  }
  // A hand-edited link may name an origin or a tag the screen cannot show: it is dropped
  // instead of becoming an invisible filter that hides every row.
  const origins = [...new Set(listValue(raw.origins))].filter((origin) =>
    ORIGINS.includes(origin as Origin),
  )
  if (origins.length > 0) search.origins = origins
  const tags = [...new Set(listValue(raw.tags))].filter((tag) => parseTag(tag) !== null)
  if (tags.length > 0) search.tags = tags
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
  const view = first(raw.view)
  if (view === 'scan' || view === 'split') search.view = view
  else if (raw.view !== undefined) search.view = undefined
  // A hand-edited list can name a block that no longer exists; the page still opens, and
  // the document says which passage was cited only when it can find one.
  const blocks = [...new Set(listValue(raw.blocks))].filter((id) => /^[\w.:-]{1,120}$/.test(id))
  if (blocks.length > 0) search.blocks = blocks
  return search
}

export function queueSearch(raw: Raw): QueueSearch {
  const job = cursorValue(raw.job)
  return job ? { job } : {}
}

export function searchSearch(raw: Raw): SearchSearch {
  const search: SearchSearch = {}
  const q = cursorValue(raw.q)
  if (q) search.q = q
  const k = intValue(raw.k, { min: 1, max: MAX_SEARCH_K })
  if (k !== undefined) search.k = k
  const candidates = intValue(raw.candidates, { min: 1, max: MAX_SEARCH_CANDIDATES })
  if (candidates !== undefined) search.candidates = candidates
  const maxPerDocument = intValue(raw.max_per_document, { min: 1, max: MAX_SEARCH_K })
  if (maxPerDocument !== undefined) search.max_per_document = maxPerDocument
  const docs = listValue(raw.docs)
  if (docs.length > 0) search.docs = docs
  return search
}

/** The chat inherits the question and the documents a search was narrowed to. */
export function chatSearch(raw: Raw): ChatSearch {
  const search: ChatSearch = {}
  const q = cursorValue(raw.q)
  if (q) search.q = q
  const docs = listValue(raw.docs)
  if (docs.length > 0) search.docs = docs
  const k = intValue(raw.k, { min: 1, max: MAX_SEARCH_K })
  if (k !== undefined) search.k = k
  const candidates = intValue(raw.candidates, { min: 1, max: MAX_SEARCH_CANDIDATES })
  if (candidates !== undefined) search.candidates = candidates
  const maxPerDocument = intValue(raw.max_per_document, { min: 1, max: MAX_SEARCH_K })
  if (maxPerDocument !== undefined) search.max_per_document = maxPerDocument
  // Only the one value the API accepts: a hand-edited `?escalation=yes` is "not asked",
  // not a truthy surprise that spends a second model loop.
  if (first(raw.escalation) === 'auto') search.escalation = 'auto'
  const thinking = first(raw.thinking)
  if (thinking === 'auto' || thinking === 'on' || thinking === 'off') {
    search.thinking = thinking
  }
  const strict = first(raw.strict)
  if (strict === '0' || strict === 'false') search.strict = false
  const open = listValue(raw.open)
  if (open.length > 0) search.open = open
  const tab = cursorValue(raw.tab)
  if (tab) search.tab = tab
  return search
}
