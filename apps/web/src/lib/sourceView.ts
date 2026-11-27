import type { Citation } from '@/api/types'

import type { DocumentRef } from '@/components/Answer'

import { citedPageLabel } from './format'

export const SOURCE_GONE = 'Документ больше недоступен'

/** The one name a source is printed under, in the answer, the panel and the clipboard. */
export function sourceName(documents: Map<string, DocumentRef>, documentId: string): string {
  const ref = documents.get(documentId)
  if (ref?.title) return ref.title
  return ref?.missing ? SOURCE_GONE : 'Документ'
}

/** Only a document the server called gone is drawn as gone. */
export function sourceUnnamed(documents: Map<string, DocumentRef>, documentId: string): boolean {
  return documents.get(documentId)?.unnamed === true
}

/** The page a citation names, or "" when the number says nothing (a one-page document). */
export function sourcePage(citation: Citation, documents: Map<string, DocumentRef>): string {
  return citedPageLabel(citation, documents.get(citation.document_id)?.pages)
}

/** Where a citation opens: its pages, and the passage inside them when it names one. */
export function citationSearch(citation: Citation): {
  page_from: number
  page_to: number
  blocks?: string[]
} {
  const blocks = citedBlocks(citation)
  return {
    page_from: citation.page_from,
    page_to: citation.page_to,
    ...(blocks.length > 0 ? { blocks } : {}),
  }
}

/** `document:from:to` — the place a citation points at, without the chunk. */
export function sourcePlace(citation: Citation): string {
  return `${citation.document_id}:${citation.page_from}:${citation.page_to}`
}

/**
 * The blocks a citation was built from, and nothing that cannot be a block id.
 *
 * A citation written before the field existed carries none (ADR-0035), and a hand-edited
 * link can carry anything: what cannot name a block on the page is dropped here instead of
 * becoming an address the document screen cannot use.
 */
export function citedBlocks(citation: Citation): string[] {
  return (citation.block_ids ?? []).filter((id) => /^[A-Za-z0-9_.:-]{1,120}$/.test(id))
}

/**
 * The same source named twice by one answer: two chunks of one page, or one passage the
 * answerer cited in two sentences. It is one place in one document, so the list prints it
 * once, with every number that pointed at it.
 *
 * The first citation of the group is the one the row opens: it carries the fragment the
 * answerer quoted, and the others are the same page from another angle.
 */
export type SourceGroup = {
  /** The row's identity: document and page window. */
  key: string
  citation: Citation
  /** The numbers the answer printed for this place, in the order they appeared. */
  numbers: number[]
}

/**
 * One row per place, not per citation. Two chunks of one page used to print twice — «1
 * Договор аренды стр. 2» and «2 Договор аренды стр. 2» — and a copied answer listed the
 * same address twice, which reads as two sources that happen to be the same.
 *
 * The grouping is by the window, not by the name: two documents with one title are two
 * places, and one document cited on pages 2 and 4 is two places as well.
 */
export function sourceGroups(citations: readonly Citation[]): SourceGroup[] {
  const order: string[] = []
  const byPlace = new Map<string, { citation: Citation; numbers: number[] }>()
  citations.forEach((citation, index) => {
    const place = sourcePlace(citation)
    const seen = byPlace.get(place)
    if (seen) {
      seen.numbers.push(index + 1)
      return
    }
    order.push(place)
    byPlace.set(place, { citation, numbers: [index + 1] })
  })
  return order.map((place) => {
    const group = byPlace.get(place)!
    return { key: place, citation: group.citation, numbers: group.numbers }
  })
}

/**
 * The numbers on one row's square: `3` for one citation, `3, 4` when the answer named the
 * same page twice. A range would lie — `[1]` and `[4]` of one page are two citations, not
 * four numbers on one passage.
 */
export function rowNumbers(numbers: readonly number[]): string {
  return numbers.join(', ')
}

/** A source that is gone is named as gone and has no address to offer. */
export function sourceMissing(citation: Citation, documents: Map<string, DocumentRef>): boolean {
  return documents.get(citation.document_id)?.missing === true
}
