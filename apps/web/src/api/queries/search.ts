import { keepPreviousData, useQuery } from '@tanstack/react-query'

import * as api from '@/api/client'
import { searchKeys } from '@/api/keys'

/**
 * Retrieval without the answerer. A result is cached per exact request, because `k` and
 * `candidates` change what the server returns, not only how much of it is shown.
 */
export function useChunkSearch(
  params: {
    q: string
    k: number
    candidates?: number | undefined
    max_per_document?: number | undefined
    docs?: string[] | undefined
  },
  enabled = true,
) {
  const q = params.q.trim()
  return useQuery({
    queryKey: searchKeys.chunk({ ...params, q }),
    queryFn: () =>
      api.search({
        query: q,
        k: params.k,
        candidates: params.candidates,
        maxPerDocument: params.max_per_document,
        documentIds: params.docs,
      }),
    enabled: enabled && q.length > 0,
    // `k` is part of the key, so "Показать ещё" used to empty the card and jump the list
    // to the top while the wider window travelled. The old answer stays until the new one
    // lands.
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  })
}
