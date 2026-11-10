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
 * Where a citation lives in the reader: the document, opened on the cited pages. A copied
 * answer keeps this address, so the source stays checkable outside the app.
 */
export function citationPath(citation: Citation): string {
  const query = new URLSearchParams({
    page_from: String(citation.page_from),
    page_to: String(citation.page_to),
  })
  return `/corpus/${encodeURIComponent(citation.document_id)}?${query.toString()}`
}

/** The same address as a link a person can paste into a chat or an email. */
export function citationUrl(citation: Citation, origin: string): string {
  return `${origin}${citationPath(citation)}`
}
