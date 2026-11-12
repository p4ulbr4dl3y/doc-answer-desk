/**
 * Where the words of a query stand in a document.
 *
 * A count was enough while the find bar could only say how many there are. A search that is
 * supposed to *send the reader somewhere* needs the places: which block, and which row of a
 * table - an address, not a number. The reading rules themselves stay in `document.ts`, next
 * to the highlighting that draws the same matches; this module only walks them.
 */

import type { Block } from './document'
import { highlight, matchCount, queryPattern } from './document'

/**
 * Where each match of the query stands, in document order.
 *
 * The count alone was enough while the find bar could only say how many there are; a search
 * that has to *know* its matches - which block, which page, whether the table it landed in
 * is shown whole - needs the places, not the number. `countHits` is this function's length,
 * so the two can never disagree about what a match is.
 */
export type BlockMatch = {
  /** Index of the block among the blocks handed in. */
  block: number
  /** Index of the table row inside a table block; `null` for text. */
  row: number | null
}

export function findMatches(blocks: readonly Block[], query: string): BlockMatch[] {
  const pattern = queryPattern(query)
  if (!pattern) return []
  const found: BlockMatch[] = []
  blocks.forEach((block, index) => {
    // A table's row is the address of a match inside it: the reader is sent to a row, not to
    // "somewhere in the table", and a cut table has to reveal the row it was sent to.
    const entries: { row: number | null; texts: string[] }[] =
      block.kind === 'table'
        ? block.rows.map((row, at) => ({ row: at, texts: row.cells.map((cell) => cell.text) }))
        : [{ row: null, texts: [block.text] }]
    for (const entry of entries) {
      const total = entry.texts.reduce((sum, text) => sum + matchCount(text, pattern), 0)
      for (let hit = 0; hit < total; hit += 1) {
        found.push({ block: index, row: entry.row })
      }
    }
  })
  return found
}

export function countHits(blocks: readonly Block[], query: string): number {
  return findMatches(blocks, query).length
}

/**
 * The first row of a table a query lands in, or `null`.
 *
 * The find bar marks every cell it matches; this answers *which row of this table* to open
 * for, so a table does not have to parse the search itself or look into the DOM for it.
 */
export function firstHitRow(
  rows: readonly { cells: readonly { text: string }[] }[],
  query: string,
): number | null {
  for (const [index, row] of rows.entries()) {
    if (row.cells.some((cell) => highlight(cell.text, query).some((part) => part.hit))) {
      return index
    }
  }
  return null
}
