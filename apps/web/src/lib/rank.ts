/**
 * How a typed query ranks a list. Typing is the same gesture in the command palette and
 * in the document picker, so a query that puts "Договор аренды" first in one puts it
 * first in the other. Deterministic, no fuzzy score: the same query renders the same list
 * every time (`docs/DESIGN.md`, §14).
 */

/**
 * 0 - the name starts with the query, 1 - one of its words does, 2 - it occurs inside,
 * -1 - not a match. Lower is better.
 */
function score(name: string, query: string): number {
  const haystack = name.toLocaleLowerCase('ru')
  if (haystack.startsWith(query)) return 0
  if (haystack.split(/\s+/).some((word) => word.startsWith(query))) return 1
  return haystack.includes(query) ? 2 : -1
}

/** A field is a band of ranks: every name match outranks every file-name match. */
const FIELD = 3

/** What is printed in a row is searchable, so a row answers by all of its lines. */
function fieldsOf(value: string | readonly string[]): readonly string[] {
  const list = typeof value === 'string' ? [value] : value
  return list.filter((field) => field.trim().length > 0)
}

function scoreFields(fields: readonly string[], needle: string): number {
  let best = -1
  fields.forEach((field, index) => {
    const found = score(field, needle)
    if (found < 0) return
    const rank = found + FIELD * index
    if (best < 0 || rank < best) best = rank
  })
  return best
}

/**
 * Whether a line answers the query, by the same rule the ranking uses. A reader who can see
 * `PP_RF_Vorposy.pdf` in the row will type part of it, and the list has to agree.
 */
export function matchesQuery(text: string, query: string): boolean {
  const needle = query.trim().toLocaleLowerCase('ru')
  return needle ? score(text, needle) >= 0 : true
}

/**
 * Prefix beats a word prefix beats a substring; a later field beats nothing; equal scores
 * keep the order they came in,
 * which is already meaningful (actions first, newest dialogue before older ones, the
 * corpus in its own order). The sort is stable by index, so the same input always renders
 * the same list.
 */
export function rankBy<T>(
  query: string,
  items: readonly T[],
  fieldsOfItem: (item: T) => string | readonly string[],
): readonly T[] {
  const needle = query.trim().toLocaleLowerCase('ru')
  if (!needle) return items
  return items
    .map((item, order) => ({
      item,
      order,
      rank: scoreFields(fieldsOf(fieldsOfItem(item)), needle),
    }))
    .filter((entry) => entry.rank >= 0)
    .sort((left, right) => left.rank - right.rank || left.order - right.order)
    .map((entry) => entry.item)
}
