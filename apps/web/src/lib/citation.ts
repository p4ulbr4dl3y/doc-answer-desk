import type { Citation } from '@/api/types'

/**
 * A citation's address in a link and in a tab. The page window is part of it: the same
 * document opened at two passages is two tabs, and reopening one must not create a third.
 */
export function citationKey(citation: Citation): string {
  return `${citation.document_id}:${citation.page_from}:${citation.page_to}`
}

/**
 * Where a citation lives in the reader: the document, opened on the cited pages.
 *
 * The pages are the window; `blocks` is the passage inside it. The server puts the chunk's
 * `block_ids` on every citation (ADR-0035), so the page a reader lands on can mark the
 * blocks the answer actually used instead of the whole page. Older sessions carry none,
 * and the address is then exactly what it used to be - the query is absent, not empty.
 */
export function citationPath(citation: Citation): string {
  const query = new URLSearchParams({
    page_from: String(citation.page_from),
    page_to: String(citation.page_to),
  })
  const blocks = citedBlocks(citation)
  if (blocks.length > 0) query.set('blocks', blocks.join(','))
  return `/corpus/${encodeURIComponent(citation.document_id)}?${query.toString()}`
}

/**
 * The blocks a citation points at, as block ids. Empty for a record written before the
 * field existed or by a plugin that does not fill it: the reader then sees no highlight,
 * which is honest, rather than a highlight of the wrong block.
 */
export function citedBlocks(citation: Citation): string[] {
  return (citation.block_ids ?? []).filter((id) => typeof id === 'string' && id.length > 0)
}

/** The same address as a link a person can paste into a chat or an email. */
export function citationUrl(citation: Citation, origin: string): string {
  return `${origin}${citationPath(citation)}`
}
