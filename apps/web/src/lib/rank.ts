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

/**
 * Prefix beats a word prefix beats a substring; equal scores keep the order they came in,
 * which is already meaningful (actions first, newest dialogue before older ones, the
 * corpus in its own order). The sort is stable by index, so the same input always renders
 * the same list.
 */
export function rankBy<T>(
  query: string,
  items: readonly T[],
  nameOf: (item: T) => string,
): readonly T[] {
  const needle = query.trim().toLocaleLowerCase('ru')
  if (!needle) return items
  return items
    .map((item, order) => ({ item, order, rank: score(nameOf(item), needle) }))
    .filter((entry) => entry.rank >= 0)
    .sort((left, right) => left.rank - right.rank || left.order - right.order)
    .map((entry) => entry.item)
}
