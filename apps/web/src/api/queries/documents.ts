import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useMemo } from 'react'

import * as api from '@/api/client'
import { listDocuments } from '@/api/corpus'
import type { CorpusSort } from '@/api/corpus'
import { documentKeys, sourceKeys } from '@/api/keys'
import type { DocumentsResponse, DocumentInfo } from '@/api/types'
import { documentOption } from '@/lib/format'
import { CORPUS_PAGE_SIZE } from '@/lib/search'

export function useSources(enabled = true) {
  return useQuery({
    queryKey: sourceKeys.all,
    queryFn: api.sources,
    enabled,
  })
}

/** `enabled` lets a screen that only sometimes needs names avoid a fetch until then. */
export function useDocuments(after?: string, limit?: number, enabled = true) {
  return useQuery({
    queryKey: documentKeys.list(after, limit),
    queryFn: () => listDocuments({ after, limit }),
    enabled,
  })
}

/**
 * One page of the corpus that matches a typed query, searched on the server before the
 * cursor — so a document past the page a screen already loaded is still found, and `total`
 * counts the whole corpus rather than what happened to be in memory.
 *
 * One page is enough for a picker: the row that lists the cut says to narrow the query. The
 * previous answer stays on screen while the next one travels (`placeholderData`), because a
 * list that blanks on every letter reads as a list that lost the corpus.
 */
export function useDocumentSearch(q: string, limit = CORPUS_PAGE_SIZE, enabled = true) {
  const needle = q.trim()
  return useQuery({
    queryKey: documentKeys.corpus(needle, 'id', limit),
    queryFn: () => listDocuments({ limit, q: needle, sort: 'id' }),
    enabled: enabled && needle.length > 0,
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  })
}

/**
 * One filtered corpus, page by page. Search, order and the filter chips all run on the
 * server, before the cursor, so `total`, the facets and `next_after` describe the same set
 * the reader is looking at. There is no hidden ceiling: `fetchNextPage` is the only thing
 * that loads more.
 *
 * `filters` is the serialized chip set (`origin` tokens and `key=value` tags). It is part of
 * the cache address, so narrowing the list asks the server rather than hiding rows the
 * client happens to hold — that was the defect ADR-0065 names: a tagged document on a page
 * nobody had loaded was unfindable while `total` kept counting the whole corpus.
 */
export function useCorpusIndex(
  q = '',
  sort: CorpusSort = 'id',
  limit = 50,
  enabled = true,
  filters: { origins?: readonly string[]; attrs?: readonly string[] } = {},
) {
  const origins = filters.origins ?? []
  const attrs = filters.attrs ?? []
  return useInfiniteQuery({
    queryKey: documentKeys.corpus(q.trim(), sort, limit, `${origins.join(',')}|${attrs.join(',')}`),
    queryFn: ({ pageParam }) =>
      listDocuments({ after: pageParam, limit, q: q.trim(), sort, origins, attrs }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_after ?? undefined,
    enabled,
    // A new query or order keeps the current page on screen while the next one travels:
    // replacing the list with a skeleton on every letter reads as a lost corpus.
    placeholderData: keepPreviousData,
  })
}

export function documentsOf(data: { pages: DocumentsResponse[] } | undefined): DocumentInfo[] {
  return data?.pages.flatMap((page) => page.documents) ?? []
}

/**
 * Names and existence for documents a citation names but the loaded corpus page does not
 * hold. `pages` returns `page_count: 0` for an unknown id, which is exactly the "removed
 * or reindexed" answer a stale citation needs.
 */
export function useDocumentLookup(documentIds: readonly string[]) {
  return useQueries({
    queries: documentIds.map((documentId) => ({
      queryKey: documentKeys.pages(documentId, 0, 0),
      queryFn: () => api.documentPages(documentId, { from: 0, to: 0 }),
      staleTime: 60_000,
    })),
  })
}

/** What a screen needs to name a document it only knows by id. */
export type DocumentRef = {
  name: string
  /** How many pages the document has; `1` means a page number adds nothing. */
  pages: number
  /**
   * The file it came from. Two documents may share a title ("ПУБЛИЧНАЯ ОФЕРТА" three
   * times) and only the file tells them apart, so a screen showing both can say which.
   */
  file?: string
}

/**
 * Names for a set of ids: the first corpus page covers most of them, the rest are looked
 * up once each. `null` means the id is no longer in the index.
 */
export function useDocumentNames(documentIds: readonly string[]): Map<string, DocumentRef | null> {
  const corpus = useDocuments(undefined, 200)
  const known = useMemo(() => {
    const refs = new Map<string, DocumentRef>()
    for (const document of corpus.data?.documents ?? []) {
      // One naming rule for every list and every lookup (`lib/format`).
      const row = documentOption(document)
      refs.set(document.document_id, {
        name: row.name,
        pages: document.page_to - document.page_from + 1,
        file: row.meta,
      })
    }
    return refs
  }, [corpus.data?.documents])
  // Wait for the corpus page: otherwise every id is "unknown" for one render and a screen
  // fires a request per document before the names arrive.
  const unknown = useMemo(() => {
    if (corpus.isPending) return []
    const ids = new Set<string>()
    for (const documentId of documentIds) {
      if (!known.has(documentId)) ids.add(documentId)
    }
    return [...ids]
  }, [documentIds, known, corpus.isPending])
  const lookups = useDocumentLookup(unknown)
  return useMemo(() => {
    const refs = new Map<string, DocumentRef | null>()
    for (const [documentId, ref] of known) refs.set(documentId, ref)
    unknown.forEach((documentId, index) => {
      const data = lookups[index]?.data
      const row = data ? documentOption(data) : null
      refs.set(
        documentId,
        row && data && data.page_count > 0
          ? { name: row.name, pages: data.page_count, file: row.meta }
          : null,
      )
    })
    return refs
  }, [known, unknown, lookups])
}

/**
 * A rename or a tag is a write to one row: the corpus list and the open document refetch.
 * The mutation returns the fresh row so a caller can show it without waiting.
 */
export function useUpdateDocumentMeta() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({
      documentId,
      title,
      attrs,
    }: {
      documentId: string
      title?: string
      attrs?: Record<string, string>
    }) => api.updateDocumentMeta(documentId, { title, attrs }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: documentKeys.all })
    },
  })
}

/** A hard delete: every read of the corpus is stale afterwards. */
export function useDeleteDocument() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: api.deleteDocument,
    onSuccess: () => {
      // The prefix covers the indexed corpus and every per-document reader.
      void client.invalidateQueries({ queryKey: documentKeys.all })
    },
  })
}
