import type { useNavigate } from '@tanstack/react-router'
import { useCallback, useDeferredValue, useEffect, useState } from 'react'

import { KEEP_PLACE } from '@/lib/nav'
import { CORPUS_PAGE_SIZE } from '@/lib/search'

/**
 * The text search on `/corpus`, kept responsive in the field and mirrored in `?q=`.
 *
 * Local state keeps spaces and composition untouched while typing; once the deferred
 * trimmed needle settles, the URL updates via `KEEP_PLACE` so a reload or a shared link
 * opens on the same narrowed list.
 */
export function useCorpusQuery(
  urlQuery: string | undefined,
  navigate: ReturnType<typeof useNavigate>,
) {
  const external = urlQuery ?? ''
  const [draft, setDraft] = useState<{ synced: string; value: string }>(() => ({
    synced: external,
    value: external,
  }))

  const query =
    draft.synced === external || draft.value.trim() === external ? draft.value : external
  const needle = useDeferredValue(query.trim())

  const setQuery = useCallback(
    (value: string) => {
      setDraft({ synced: external, value })
    },
    [external],
  )

  useEffect(() => {
    if (needle === external) return
    void navigate({
      to: '/corpus',
      search: (prev) => ({
        ...prev,
        limit: prev.limit ?? CORPUS_PAGE_SIZE,
        q: needle || undefined,
      }),
      ...KEEP_PLACE,
    })
  }, [needle, external, navigate])

  return { query, setQuery, needle }
}
