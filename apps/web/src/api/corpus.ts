/**
 * The corpus list: the one endpoint whose query is a small language rather than a cursor.
 *
 * It lives beside `client.ts` and not inside it: the query grew a filter set (`origin`,
 * `attrs`), and a transport module that keeps every endpoint's parameters becomes the file
 * the size gate is about (ADR-0060). The transport — token, error envelope, generated types
 * — is still `client.ts`; this module only builds a request.
 */

import { client, send } from './client'
import type { DocumentsResponse } from './types'

export type CorpusSort = 'id' | 'title' | 'pages' | 'chunks' | 'added' | 'relevance'

/**
 * One page of the corpus, narrowed on the server.
 *
 * `origins` repeats (`?origin=upload&origin=path`, any of) and `attrs` repeats as
 * `key=value` (all of), which is what the filter chips send. Both go through the generated
 * query type, so a token the API does not accept is a compile error rather than a list that
 * quietly answers with everything (ADR-0065).
 */
export function listDocuments(params: {
  after?: string
  limit?: number
  q?: string
  sort?: CorpusSort
  origins?: readonly string[]
  attrs?: readonly string[]
  /** Exactly these documents, in this order: a list that knows its ids asks once. */
  ids?: readonly string[]
}): Promise<DocumentsResponse> {
  return send(
    client.GET('/v1/documents', {
      params: {
        query: {
          after: params.after ?? null,
          limit: params.limit,
          q: params.q?.trim() || null,
          sort: params.sort,
          // An empty list is an absent filter, not `?origin=`: the wire means "any of",
          // and an empty set would mean "none of".
          origin: params.origins?.length ? [...params.origins] : undefined,
          attrs: params.attrs?.length ? [...params.attrs] : undefined,
          ids: params.ids?.length ? [...params.ids] : undefined,
        },
      },
    }),
  )
}
