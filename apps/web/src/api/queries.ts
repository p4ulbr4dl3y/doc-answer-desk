import {
  useInfiniteQuery,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useRef } from 'react'

import * as api from './client'
import type { CorpusSort } from './client'
import type { DocumentsResponse, DocumentInfo, MeResponse } from './types'

export const queryKeys = {
  me: ['me'] as const,
  sources: ['sources'] as const,
  jobs: ['jobs'] as const,
  job: (jobId: string) => ['jobs', jobId] as const,
  documents: (after?: string, limit?: number) =>
    ['documents', after ?? null, limit ?? null] as const,
  corpus: (q: string, sort: CorpusSort, limit: number) =>
    ['documents', 'index', q, sort, limit] as const,
  pages: (documentId: string, from?: number, to?: number) =>
    ['documents', documentId, 'pages', from ?? null, to ?? null] as const,
  pageImage: (documentId: string, index: number, maxSide: number) =>
    ['documents', documentId, 'page-image', index, maxSide] as const,
  sessions: ['sessions'] as const,
  session: (sessionId: string) => ['sessions', sessionId] as const,
  search: (params: {
    q: string
    k: number
    candidates?: number | undefined
    max_per_document?: number | undefined
    docs?: string[] | undefined
  }) =>
    [
      'search',
      params.q,
      params.k,
      params.candidates ?? null,
      params.max_per_document ?? null,
      params.docs?.join(',') ?? '',
    ] as const,
}

/** `*` is the local principal; a token deployment names each scope explicitly. */
export function can(me: MeResponse | undefined, scope: string): boolean {
  return Boolean(me?.scopes.some((value) => value === '*' || value === scope))
}

export function useMe() {
  return useQuery({
    queryKey: queryKeys.me,
    queryFn: api.me,
    staleTime: 60_000,
  })
}

export function useSources(enabled = true) {
  return useQuery({
    queryKey: queryKeys.sources,
    queryFn: api.sources,
    enabled,
  })
}

export function useDocuments(after?: string, limit?: number) {
  return useQuery({
    queryKey: queryKeys.documents(after, limit),
    queryFn: () => api.listDocuments({ after, limit }),
  })
}

/**
 * One filtered corpus, page by page. Search and order run on the server, before the
 * cursor, so `total` and `next_after` describe the same set the reader is looking at.
 * There is no hidden ceiling: `fetchNextPage` is the only thing that loads more.
 */
export function useCorpusIndex(q = '', sort: CorpusSort = 'id', limit = 50, enabled = true) {
  return useInfiniteQuery({
    queryKey: queryKeys.corpus(q.trim(), sort, limit),
    queryFn: ({ pageParam }) => api.listDocuments({ after: pageParam, limit, q: q.trim(), sort }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_after ?? undefined,
    enabled,
  })
}

export function documentsOf(data: { pages: DocumentsResponse[] } | undefined): DocumentInfo[] {
  return data?.pages.flatMap((page) => page.documents) ?? []
}

/** The canonical pages: the document the OCR produced (ADR-0031). */
export function usePages(documentId: string, from?: number, to?: number) {
  return useQuery({
    queryKey: queryKeys.pages(documentId, from, to),
    queryFn: () => api.documentPages(documentId, { from, to }),
    enabled: documentId.length > 0,
  })
}

/** One page as a raster, cached by document, index and long side. */
export function usePageImage(documentId: string, index: number, maxSide = 1600) {
  return useQuery({
    queryKey: queryKeys.pageImage(documentId, index, maxSide),
    queryFn: () => api.pageImage(documentId, index, maxSide),
    enabled: documentId.length > 0 && index >= 0,
    // Page bytes are addressed by content hash; the same key can never mean another image.
    staleTime: Infinity,
    gcTime: 10 * 60_000,
  })
}

/**
 * Names and existence for documents a citation names but the loaded corpus page does not
 * hold. `pages` returns `page_count: 0` for an unknown id, which is exactly the "removed
 * or reindexed" answer a stale citation needs.
 */
export function useDocumentLookup(documentIds: readonly string[]) {
  return useQueries({
    queries: documentIds.map((documentId) => ({
      queryKey: queryKeys.pages(documentId, 0, 0),
      queryFn: () => api.documentPages(documentId, { from: 0, to: 0 }),
      staleTime: 60_000,
    })),
  })
}

/** Newest dialogues first; `before` walks the whole journal, not a fixed tail. */
export function useSessions(limit = 20) {
  return useInfiniteQuery({
    queryKey: [...queryKeys.sessions, 'list', limit],
    queryFn: ({ pageParam }) => api.listSessions({ before: pageParam, limit }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_before ?? undefined,
  })
}

/**
 * Older messages are fetched backwards from the newest page (`before` is a `seq`).
 * Pages are therefore newest-first; the screen flattens them in reverse to render a
 * dialogue in reading order.
 */
export function useSession(sessionId: string, limit = 30) {
  return useInfiniteQuery({
    queryKey: queryKeys.session(sessionId),
    queryFn: ({ pageParam }) => api.sessionDetail(sessionId, { before: pageParam, limit }),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (last) => last.next_before ?? undefined,
    enabled: sessionId.length > 0,
  })
}

export function useJobs(enabled = true) {
  return useQuery({
    queryKey: queryKeys.jobs,
    queryFn: api.jobs,
    enabled,
    refetchInterval: (query) => {
      const running = query.state.data?.jobs.some(
        (job) => job.state === 'queued' || job.state === 'running',
      )
      return running ? 2_000 : false
    },
  })
}

export function useJob(jobId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.job(jobId ?? ''),
    queryFn: () => api.job(jobId ?? ''),
    enabled: enabled && Boolean(jobId),
    refetchInterval: (query) => {
      const state = query.state.data?.state
      return state === 'queued' || state === 'running' ? 1_500 : false
    },
  })
}

export function useAsk() {
  const client = useQueryClient()
  const inFlight = useRef<AbortController | null>(null)
  const mutation = useMutation({
    mutationFn: (body: Parameters<typeof api.ask>[0]) => {
      inFlight.current?.abort()
      inFlight.current = new AbortController()
      return api.ask(body, inFlight.current.signal)
    },
    onSuccess: (_answer, variables) => {
      // The prefix covers both the session list and the dialogue itself.
      void client.invalidateQueries({ queryKey: queryKeys.sessions })
      if (variables.session) {
        void client.invalidateQueries({ queryKey: queryKeys.session(variables.session) })
      }
    },
  })
  return {
    ...mutation,
    /** Stop waiting. The server may still finish the answer; the reader is not blocked. */
    cancel: () => inFlight.current?.abort(),
  }
}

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
    queryKey: queryKeys.search({ ...params, q }),
    queryFn: () =>
      api.search({
        query: q,
        k: params.k,
        candidates: params.candidates,
        maxPerDocument: params.max_per_document,
        documentIds: params.docs,
      }),
    enabled: enabled && q.length > 0,
    staleTime: 30_000,
  })
}

export function useIngest() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: api.ingest,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.jobs })
    },
  })
}

/** Queue OCR for one uploaded file; the job appears in the same list as a connector run. */
export function useUpload() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ file, title }: { file: File; title: string }) => api.uploadDocument(file, title),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.jobs })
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
      void client.invalidateQueries({ queryKey: ['documents'] })
    },
  })
}

/** A read-only diff of connector and index; the mutation shape keeps one loading state. */
export function useScanSources() {
  return useMutation({ mutationFn: api.scanSources })
}

/**
 * Stop a job. The server answers with the job as it is now, so the detail view updates
 * immediately; polling finishes the transition when the last OCR await returns.
 */
export function useCancelJob() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: api.cancelJob,
    onSuccess: (job) => {
      client.setQueryData(queryKeys.job(job.job_id), job)
      void client.invalidateQueries({ queryKey: queryKeys.jobs })
    },
  })
}
