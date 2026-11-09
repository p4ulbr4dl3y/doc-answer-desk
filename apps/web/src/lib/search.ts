/**
 * Route search params, parsed once at the URL boundary.
 *
 * TanStack Router hands `validateSearch` a `Record<string, unknown>` because a URL is
 * text. Screens must never parse it again: a bad `?page_from=abc` becomes "no window",
 * not `NaN` deep inside a request.
 */

import type { SearchHit } from '@/api/types'
import { tidyPassage } from '@/lib/snippet'
import { ORIGINS, parseTag } from '@/lib/corpus'
import type { Origin } from '@/lib/corpus'
import { matchCount, queryPattern } from '@/lib/document'
import { BOUNDS } from '@/lib/wire'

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
 * The orderings a reader can pick, in the order the control lists them. The wire also
 * accepts `id` and `chunks`; neither answers a question this list is asked (`chunks`
 * tracks pages at about one per page, so it repeats the page column).
 */
export const CORPUS_SORTS = ['title', 'pages'] as const

export type CorpusSortOption = (typeof CORPUS_SORTS)[number]

export type CorpusSearch = {
  limit: number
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
  const sort = first(raw.sort)
  if (typeof sort === 'string' && CORPUS_SORTS.includes(sort as CorpusSortOption)) {
    search.sort = sort as CorpusSortOption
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
  return search
}

export function queueSearch(raw: Raw): QueueSearch {
  const job = cursorValue(raw.job)
  return job ? { job } : {}
}

/**
 * Document ids may arrive as `?docs=a,b` (a readable link) or as `?docs=a&docs=b`
 * (a library default). Both mean the same set, and neither may produce an empty token.
 */
function listValue(value: unknown): string[] {
  const values = Array.isArray(value) ? value : [value]
  return values
    .flatMap((item) => {
      if (typeof item !== 'string') return []
      // A library default encodes arrays as JSON; a hand-written link uses commas. Both
      // mean the same list, and neither may leak brackets into a document id.
      const text = item.trim()
      if (text.startsWith('[')) {
        try {
          const parsed: unknown = JSON.parse(text)
          if (Array.isArray(parsed)) return parsed.filter((one) => typeof one === 'string')
        } catch {
          return [text]
        }
      }
      return text.split(',')
    })
    .map((item) => item.trim())
    .filter(Boolean)
}

/**
 * Readable links: `?docs=doc-1,doc-2`, not `?docs=["doc-1","doc-2"]`. The router uses this
 * for every screen, so no route has to remember how arrays are spelled in a URL.
 */
export function stringifySearch(search: Record<string, unknown>): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(search)) {
    if (value === undefined || value === null || value === '') continue
    if (Array.isArray(value)) {
      const items = value.filter((item) => typeof item === 'string' && item.trim())
      if (items.length > 0) params.set(key, items.join(','))
      continue
    }
    params.set(key, String(value))
  }
  const text = params.toString()
  return text ? `?${text}` : ''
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
  const strict = first(raw.strict)
  if (strict === '0' || strict === 'false') search.strict = false
  const open = listValue(raw.open)
  if (open.length > 0) search.open = open
  const tab = cursorValue(raw.tab)
  if (tab) search.tab = tab
  return search
}

/**
 * How a match was found, in words a reader of documents understands. The kind is data on
 * the wire; `cosine`, `rrf` and `bm25` never reach the screen.
 */
export function matchKindLabel(kind: string): string {
  switch (kind) {
    case 'cosine':
      return 'по смыслу'
    case 'rerank':
      return 'уточнённый'
    case 'lexical':
    case 'bm25':
      return 'по словам'
    case 'rrf':
      return 'смешанный'
    default:
      return 'найденный'
  }
}

/**
 * Retrieval always answers with `k` nearest fragments, however far away they are: a typo
 * comes back as ten confident-looking places. The screen may not invent a relevance
 * floor, but it can state what it can see - whether the words are in the text at all.
 *
 * `exact` holds the fragments where a word from the query actually appears; `related`
 * holds what the reranker thought was close. Order inside each is the server's.
 *
 * Presence is judged on the window the row prints (`snippet`), not on the whole chunk: the
 * row marks the words it shows, so a chunk whose match lies past the window would claim a
 * match it does not display. A window the server could not choose by stem is the head of
 * the chunk - which is exactly the case where the words are somewhere else.
 */
export function splitHits(
  hits: readonly SearchHit[],
  query: string,
): { exact: SearchHit[]; related: SearchHit[] } {
  const pattern = queryPattern(query)
  const exact: SearchHit[] = []
  const related: SearchHit[] = []
  // Overlapping chunk windows repeat the same paragraph inside one document; a place that
  // says the same thing twice is one place, not two rows.
  const seen = new Set<string>()
  for (const hit of hits) {
    const text = tidyPassage(hit.snippet_plain || hit.snippet || hit.text_plain || hit.text)
    const key = `${hit.document_id}|${text.toLocaleLowerCase('ru-RU').slice(0, 160)}`
    if (seen.has(key)) continue
    seen.add(key)
    // A query of one letter has no words to look for, so nothing can be claimed about
    // whether they are present: the list is shown as it came.
    const marked = pattern ? matchCount(text, pattern) > 0 : true
    ;(marked ? exact : related).push(hit)
  }
  return { exact, related }
}
