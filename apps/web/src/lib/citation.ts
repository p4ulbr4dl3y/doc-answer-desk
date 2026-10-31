import type { Citation } from '@/api/types'

/**
 * A citation's address in a link and in a tab. The page window is part of it: the same
 * document opened at two passages is two tabs, and reopening one must not create a third.
 */
export function citationKey(citation: Citation): string {
  return `${citation.document_id}:${citation.page_from}:${citation.page_to}`
}
