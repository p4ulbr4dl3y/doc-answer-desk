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
 * Names for a set of ids, one page-0 lookup each.
 *
 * A corpus page used to be fetched to cover "most" ids, but that read 200 documents to
 * name a handful and still needed lookups for the rest (PERF-10). With the windowed
 * document read (PERF-12) one lookup is one page, so the number of requests follows the
 * ids actually shown. `null` means the id is no longer in the index.
 */
export function useDocumentNames(documentIds: readonly string[]): Map<string, DocumentRef | null> {
  const ids = useMemo(() => [...new Set(documentIds)], [documentIds])
  const lookups = useDocumentLookup(ids)
  return useMemo(() => {
    const refs = new Map<string, DocumentRef | null>()
    ids.forEach((documentId, index) => {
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
  }, [ids, lookups])
}

/**
 * Names for a list that already knows which documents it is about, in one request.
 *
 * A search list is ten rows and at most ten documents; asking `GET /pages?from=0&to=0` once
 * per id was ten requests for two values - a name and a page count - which is the read the
 * sources list stopped doing when citations started naming themselves (ADR-0096). The ids
 * are a set the server answers exactly (`?ids=`), so this is one read whatever the window.
 *
 * `null` means the id is not in the corpus any more: the document was deleted between the
 * search and the read, and the row says so instead of printing an id nobody can open.
 */
export function useDocumentRefs(
  hits: readonly { document_id: string }[],
): Map<string, DocumentRef | null> {
  // Keyed by the ids as a string, not by the array: a render that rebuilt the list would
  // otherwise make a new query key and a new request for the same ten documents.
  const key = useMemo(
    () => [...new Set(hits.map((hit) => hit.document_id))].sort().join(','),
    [hits],
  )
  const ids = useMemo(() => (key ? key.split(',') : []), [key])
  const list = useQuery({
    queryKey: documentKeys.corpus(ids.join(','), 'id', ids.length),
    queryFn: () => listDocuments({ ids, limit: ids.length }),
    enabled: ids.length > 0,
    staleTime: 60_000,
  })
  return useMemo(() => {
    const refs = new Map<string, DocumentRef | null>()
    const rows = new Map((list.data?.documents ?? []).map((doc) => [doc.document_id, doc]))
    for (const documentId of ids) {
      const row = rows.get(documentId)
      const option = row ? documentOption(row) : null
      refs.set(
        documentId,
        row && option ? { name: option.name, pages: row.pages, file: option.meta } : null,
      )
    }
    return refs
  }, [ids, list.data])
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
