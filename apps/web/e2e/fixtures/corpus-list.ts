/**
 * The corpus list, doubled as the server now behaves (ADR-0065).
 *
 * `q`, `origin` (repeatable, any of), `attrs` (repeatable `key=value`, all of) and the
 * facets are the server's job. A double that answered with the whole fixture set would make
 * every filter spec pass on the client's own arithmetic and prove nothing, so this module
 * repeats the server's small amount of logic: filter before the page, count the facets
 * before the chips narrow the set.
 */

/** The fields a corpus row needs for the list; the API fills the rest in. */
export type CorpusRow = {
  document_id: string
  title: string
  source_name?: string
  origin?: string
  attrs?: Record<string, string>
  [key: string]: unknown
}

const ORIGIN_TOKENS = ['upload', 'connector', 'path', 'unknown'] as const

function bucket(origin: string | undefined): string {
  return origin && (ORIGIN_TOKENS as readonly string[]).includes(origin) ? origin : 'unknown'
}

function tagPairs(url: URL): [string, string][] {
  return url.searchParams
    .getAll('attrs')
    .map((raw): [string, string] => {
      const cut = raw.indexOf('=')
      return cut < 0 ? ['', ''] : [raw.slice(0, cut), raw.slice(cut + 1)]
    })
    .filter(([key]) => key.length > 0)
}

/** The keys `sort` accepts; anything else is `id`, like the server's own default. */
type Sort = 'id' | 'title' | 'pages' | 'chunks' | 'added'

const SORTS: readonly string[] = ['title', 'pages', 'chunks', 'added'] satisfies Sort[]

/** When a row arrived; a row the fixture did not date is older than any dated one. */
function arrival(row: CorpusRow): number {
  const at = typeof row.added_at === 'string' ? Date.parse(row.added_at) : Number.NaN
  return Number.isNaN(at) ? Number.NEGATIVE_INFINITY : at
}

function compare(sort: Sort): (left: CorpusRow, right: CorpusRow) => number {
  return (left, right) => {
    const byName =
      left.title.localeCompare(right.title, 'ru-RU') ||
      left.document_id.localeCompare(right.document_id)
    if (sort === 'title') return byName
    if (sort === 'added') {
      // Newest first, and rows that arrived together read by name - the server's rule
      // (ADR-0095). Undated fixtures are one such group, so they stay alphabetical.
      const [older, newer] = [arrival(left), arrival(right)]
      return older === newer ? byName : newer - older
    }
    if (sort === 'pages' || sort === 'chunks') {
      const key = sort === 'pages' ? 'page_to' : 'chunks'
      return (
        Number(left[key] ?? 0) - Number(right[key] ?? 0) ||
        left.document_id.localeCompare(right.document_id)
      )
    }
    return left.document_id.localeCompare(right.document_id)
  }
}

/** What `GET /documents?…` answers: the page, its total, and the counts behind it. */
export function listResponse(
  rows: readonly CorpusRow[],
  url: URL,
  namespace = 'default',
): {
  namespace: string
  documents: readonly CorpusRow[]
  total: number
  next_after: string | null
  facets: {
    origins: { origin: string; count: number }[]
    attrs: { key: string; value: string; count: number }[]
  }
} {
  const q = (url.searchParams.get('q') ?? '').trim().toLocaleLowerCase('ru-RU')
  const searched = q
    ? rows.filter((row) =>
        `${row.title} ${row.source_name ?? ''}`.toLocaleLowerCase('ru-RU').includes(q),
      )
    : rows

  // Counted before the chips: a selected filter must not erase the alternatives.
  const originCounts = new Map<string, number>()
  const attrCounts = new Map<string, { key: string; value: string; count: number }>()
  for (const row of searched) {
    const key = bucket(row.origin)
    originCounts.set(key, (originCounts.get(key) ?? 0) + 1)
    for (const [name, value] of Object.entries(row.attrs ?? {})) {
      const encoded = `${name}=${value}`
      const known = attrCounts.get(encoded)
      if (known) known.count += 1
      else attrCounts.set(encoded, { key: name, value, count: 1 })
    }
  }

  const origins = url.searchParams.getAll('origin')
  const attrs = tagPairs(url)
  const filtered = searched.filter(
    (row) =>
      (origins.length === 0 || origins.includes(bucket(row.origin))) &&
      attrs.every(([key, value]) => (row.attrs ?? {})[key] === value),
  )

  // The cursor walks the filtered set: a row the filter dropped can never be a cursor, and
  // `total` counts what the filter leaves (ADR-0065).
  const sortParam = url.searchParams.get('sort')
  const sort: Sort = sortParam && SORTS.includes(sortParam) ? (sortParam as Sort) : 'id'
  const ordered = [...filtered].sort(compare(sort))
  const limit = Number(url.searchParams.get('limit') ?? 50)
  const after = url.searchParams.get('after')
  const start = after ? ordered.findIndex((row) => row.document_id === after) + 1 : 0
  const window = ordered.slice(start, start + limit)

  return {
    namespace,
    documents: window.map((row) => ({ ...row, display_name: row.title })),
    total: ordered.length,
    next_after: start + limit < ordered.length ? (window.at(-1)?.document_id ?? null) : null,
    facets: {
      origins: ORIGIN_TOKENS.filter((token) => originCounts.has(token)).map((origin) => ({
        origin,
        count: originCounts.get(origin) ?? 0,
      })),
      attrs: [...attrCounts.values()].sort(
        (left, right) =>
          right.count - left.count ||
          left.key.localeCompare(right.key) ||
          left.value.localeCompare(right.value),
      ),
    },
  }
}
