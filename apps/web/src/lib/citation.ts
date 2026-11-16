import type { Citation } from '@/api/types'

/**
 * A citation's address in a link and in a tab. The chunk id is part of it: two passages
 * on the same page are two tabs, and reopening one must not overwrite the other.
 */
export function citationKey(citation: Citation): string {
  const chunk = citation.chunk_id ? `:${citation.chunk_id}` : ''
  return `${citation.document_id}:${citation.page_from}:${citation.page_to}${chunk}`
}

/**
 * Where a citation lives in the reader: the document, opened on the cited pages, at the
 * blocks the citation was built from. A copied answer keeps this address, so the source
 * stays checkable outside the app — and inside it, the page marks the passage instead of
 * leaving the reader to find it.
 */
export function citationPath(citation: Citation): string {
  const query = new URLSearchParams({
    page_from: String(citation.page_from),
    page_to: String(citation.page_to),
  })
  if ((citation.block_ids ?? []).length > 0) query.set('blocks', citation.block_ids.join(','))
  return `/corpus/${encodeURIComponent(citation.document_id)}?${query.toString()}`
}

/**
 * The address to paste into a chat or an email.
 *
 * It is the app's own path, not `window.location.origin`: the origin a reader happens to
 * be served from is their own session's, and a link pasted from a preview host or from
 * `127.0.0.1` is a link nobody else can open. The path is what travels between readers, and
 * it opens on whichever host the colleague reached the corpus through.
 */
export function citationUrl(citation: Citation): string {
  return citationPath(citation)
}
