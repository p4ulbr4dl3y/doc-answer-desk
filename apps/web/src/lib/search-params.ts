/** URL list parsing and serialization shared by route search parameters. */

/**
 * Document ids may arrive as `?docs=a,b` (a readable link) or as `?docs=a&docs=b`
 * (a library default). Both mean the same set, and neither may produce an empty token.
 */
export function listValue(value: unknown): string[] {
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

/**
 * Every value stays the string the URL carries. The library default runs `JSON.parse` on
 * each value, so a chat question `?q=5` became the number 5, the string-only validator
 * dropped it, and the dialogue opened a session that was never asked. A repeated key
 * (`?docs=a&docs=b`) is the one place a list appears; the validators coerce the rest.
 */
export function parseSearch(searchStr: string): Record<string, unknown> {
  const params = new URLSearchParams(searchStr.startsWith('?') ? searchStr.slice(1) : searchStr)
  const search: Record<string, unknown> = {}
  for (const key of new Set(params.keys())) {
    const values = params.getAll(key)
    search[key] = values.length > 1 ? values : values[0]
  }
  return search
}
