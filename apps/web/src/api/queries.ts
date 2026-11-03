import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { ApiError, isCancelled } from '@/lib/errors'
import { CORPUS_PAGE_SIZE } from '@/lib/search'
import { documentOption } from '@/lib/format'

import * as api from './client'
import type { CorpusSort } from './client'
import { askStream } from './stream'
import type { AskStreamBody, AskStreamEvent, StepKind } from './stream'
import type {
  AskResponse,
  Citation,
  CreateKeyRequest,
  DocumentsResponse,
  DocumentInfo,
  MeResponse,
  PageLayoutBody,
  UpdateKeyRequest,
} from './types'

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
  review: (documentId: string) => ['documents', documentId, 'review'] as const,
  pageImage: (documentId: string, index: number, maxSide: number) =>
    ['documents', documentId, 'page-image', index, maxSide] as const,
  keys: ['keys'] as const,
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

/** `enabled` lets a screen that only sometimes needs names avoid a fetch until then. */
export function useDocuments(after?: string, limit?: number, enabled = true) {
  return useQuery({
    queryKey: queryKeys.documents(after, limit),
    queryFn: () => api.listDocuments({ after, limit }),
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
    queryKey: queryKeys.corpus(needle, 'id', limit),
    queryFn: () => api.listDocuments({ limit, q: needle, sort: 'id' }),
    enabled: enabled && needle.length > 0,
    placeholderData: keepPreviousData,
    staleTime: 30_000,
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

/**
 * The server's report of which pages deserve a reader (ADR-0044).
 *
 * It comes from the server, not from a copy of the rule in the browser: the chunker's policy
 * lives in one place, and a page flagged here is flagged by the code that will chunk it.
 */
export function useReview(documentId: string, enabled = true) {
  return useQuery({
    queryKey: queryKeys.review(documentId),
    queryFn: () => api.documentReview(documentId),
    enabled: documentId.length > 0 && enabled,
  })
}

/**
 * Save a corrected page. Both the reader and the report are invalidated: the page the
 * reader sees *is* the correction, and the report carries its revision, which has moved.
 */
export function usePutPageLayout(documentId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: { index: number; body: PageLayoutBody }) =>
      api.putPageLayout(documentId, input.index, input.body),
    // A refused save (409, 400, a lost connection) has also moved nothing on screen while
    // the server may have moved the page: refetch on both outcomes, so reopening the editor
    // reads the revision that actually exists instead of the one this screen remembers.
    onSettled: () => {
      void client.invalidateQueries({ queryKey: queryKeys.pages(documentId) })
      void client.invalidateQueries({ queryKey: queryKeys.review(documentId) })
    },
  })
}

/** Return a page to the machine's reading; the audit line stays on the server. */
export function useDeletePageLayout(documentId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: { index: number; expectedRevision: number }) =>
      api.deletePageLayout(documentId, input.index, input.expectedRevision),
    // Same reason as the save: a refused undo also means this screen's copy is old.
    onSettled: () => {
      void client.invalidateQueries({ queryKey: queryKeys.pages(documentId) })
      void client.invalidateQueries({ queryKey: queryKeys.review(documentId) })
    },
  })
}

/**
 * Read a rectangle of a page.
 *
 * Nothing is invalidated: the answer is text this screen is about to hand to an editor, and
 * no store moved. A refetch here would refetch a page nobody changed.
 */
export function useRecognizeRegion(documentId: string) {
  return useMutation({
    mutationFn: (input: {
      index: number
      box: { x0: number; y0: number; x1: number; y1: number }
    }) => api.recognizeRegion(documentId, input.index, input.box),
  })
}

/**
 * Rebuild the chunks of one document after a page was corrected.
 *
 * A write, so it invalidates what a write changes: every search result built from the old
 * chunks. The page and its citations already showed the correction.
 */
export function useReindexDocument(documentId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api.reindexDocument(documentId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['search'] })
      void client.invalidateQueries({ queryKey: queryKeys.review(documentId) })
    },
  })
}

/**
 * Read one page again.
 *
 * Invalidate on settle, not on success: a refused re-read means this screen's copy of the
 * page is old too, and a page that says "cannot" is exactly when someone reopens it.
 */
export function useRereadPage(documentId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (index: number) => api.rereadPage(documentId, index),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: queryKeys.pages(documentId) })
      void client.invalidateQueries({ queryKey: queryKeys.review(documentId) })
      void client.invalidateQueries({ queryKey: ['search'] })
    },
  })
}

/**
 * Queue a re-read of the whole document.
 *
 * The work happens in a job, so nothing here can invalidate a result that does not exist
 * yet; the queue screen is where it appears, and its units are documents, not pages.
 */
export function useRereadDocument(documentId: string) {
  return useMutation({ mutationFn: () => api.rereadDocument(documentId) })
}

/** The smallest render the API allows: enough to learn whether a raster exists. */
const SCAN_PROBE_SIDE = 64

/**
 * Whether a page has a raster behind it at all.
 *
 * A document added as text has pages and blocks but no image: the API answers 410/415.
 * A switch that offers "Скан" on such a page only announces its own absence, so the
 * screens ask this one cheap question first — a 64px render, cached under its own key so
 * the real viewer still fetches the size it needs.
 */
export function usePageRaster(documentId: string, index: number) {
  return useQuery({
    queryKey: ['page-raster', documentId, index],
    queryFn: () => api.pageImage(documentId, index, SCAN_PROBE_SIDE),
    enabled: documentId.length > 0 && index >= 0,
    retry: mayRetryRaster,
    staleTime: Infinity,
    gcTime: 10 * 60_000,
  })
}

/** A page that has no image and never will: the document was added as text. */
export function pageHasNoRaster(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 410 || error.status === 415)
}

/**
 * Whether asking for the raster probe again can change the answer.
 *
 * 410/415 are answers: the document was added as text and will never have a raster, so a
 * retry only repeats them. Any other failure is the server failing on a page it does have,
 * and the second ask can succeed — a probe that gave up on the first timeout hid a scan
 * that existed.
 */
export function mayRetryRaster(attempt: number, error: unknown): boolean {
  return !pageHasNoRaster(error) && attempt < 2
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

/** Newest dialogues first; `before` walks the whole journal, not a fixed tail.
 *
 * `q` narrows the history on the server, before the cursor: the column shows twenty rows,
 * and a filter applied to those twenty would answer «не найдено» about dialogues it never
 * looked at. The previous page stays on screen while the next answer travels
 * (`keepPreviousData`), so typing does not blink the list out and back in.
 */
export function useSessions(limit = 20, options: { enabled?: boolean; q?: string } = {}) {
  const needle = (options.q ?? '').trim()
  return useInfiniteQuery({
    queryKey: [...queryKeys.sessions, 'list', limit, needle],
    queryFn: ({ pageParam }) => api.listSessions({ before: pageParam, limit, q: needle }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_before ?? undefined,
    enabled: options.enabled ?? true,
    placeholderData: keepPreviousData,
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

export type LiveStep = {
  step: number
  kind: StepKind
  query: string
  hits: Citation[]
  durationMs: number
}

export type LiveTurn = {
  /** The question as typed, shown above the stream so the screen is not blank. */
  query: string
  steps: LiveStep[]
  text: string
  phase: 'streaming' | 'done'
  answer: AskResponse | null
  /** Epoch ms the turn started: the live line counts its own wait, not the page's. */
  startedAt: number
}

function withStep(steps: LiveStep[], event: Extract<AskStreamEvent, { type: 'step' }>): LiveStep[] {
  const next: LiveStep = {
    step: event.step,
    kind: event.kind,
    query: event.query,
    hits: [],
    durationMs: 0,
  }
  return [...steps.filter((item) => item.step !== event.step), next].sort(
    (left, right) => left.step - right.step,
  )
}

function withHits(steps: LiveStep[], event: Extract<AskStreamEvent, { type: 'hits' }>): LiveStep[] {
  const found: LiveStep = {
    step: event.step,
    kind: event.kind,
    query: event.query,
    hits: event.hits,
    durationMs: event.durationMs,
  }
  const known = steps.some((item) => item.step === event.step)
  return known
    ? steps.map((item) => (item.step === event.step ? found : item))
    : [...steps, found].sort((left, right) => left.step - right.step)
}

/**
 * Ask one question and watch the turn: steps arrive, then text, then the whole answer.
 *
 * The streamed text is a preview; `answer` is the truth. Keeping both means a client that
 * missed every delta still ends with exactly what the journal recorded. Aborting clears
 * the preview and reports nothing: a stopped turn is not a failure.
 */
export function useLiveAsk() {
  const client = useQueryClient()
  const inFlight = useRef<AbortController | null>(null)
  const [live, setLive] = useState<LiveTurn | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [pending, setPending] = useState(false)

  useEffect(() => () => inFlight.current?.abort(), [])

  const cancel = useCallback(() => {
    inFlight.current?.abort()
    inFlight.current = null
    setPending(false)
    setLive(null)
  }, [])

  const ask = useCallback(
    async (body: AskStreamBody): Promise<AskResponse | null> => {
      inFlight.current?.abort()
      const controller = new AbortController()
      inFlight.current = controller
      setError(null)
      setPending(true)
      setLive({
        query: body.query.trim(),
        steps: [],
        text: '',
        phase: 'streaming',
        answer: null,
        startedAt: Date.now(),
      })
      // A superseded turn must not write into the turn that replaced it. The check runs
      // now, not inside the updater: React may defer updaters past `finally`.
      const update = (change: (prev: LiveTurn) => LiveTurn) => {
        if (inFlight.current !== controller) return
        setLive((prev) => (prev ? change(prev) : prev))
      }
      try {
        let answer: AskResponse | null = null
        for await (const event of askStream(body, controller.signal)) {
          if (event.type === 'step') {
            update((prev) => ({ ...prev, steps: withStep(prev.steps, event) }))
          } else if (event.type === 'hits') {
            update((prev) => ({ ...prev, steps: withHits(prev.steps, event) }))
          } else if (event.type === 'delta') {
            update((prev) => ({ ...prev, text: prev.text + event.text }))
          } else {
            answer = event.response
            update((prev) => ({
              ...prev,
              text: event.response.answer.text,
              phase: 'done',
              answer: event.response,
            }))
          }
        }
        if (inFlight.current !== controller) return null
        if (!answer) {
          // A stream that ended without an answer is a failure, not an empty answer.
          setLive(null)
          setError(new Error('Ответ не пришёл. Попробуйте ещё раз.'))
          return null
        }
        // The journal is written before the stream closes, so the refetch sees the turn.
        void client.invalidateQueries({ queryKey: queryKeys.sessions })
        if (body.session) {
          void client.invalidateQueries({ queryKey: queryKeys.session(body.session) })
        }
        return answer
      } catch (cause) {
        if (inFlight.current !== controller) return null
        setLive(null)
        if (isCancelled(cause)) return null
        setError(cause)
        // The caller restores the question: a failure is not a delivered answer.
        throw cause
      } finally {
        if (inFlight.current === controller) {
          inFlight.current = null
          setPending(false)
        }
      }
    },
    [client],
  )

  return { ask, cancel, live, pending, error }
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
      void client.invalidateQueries({ queryKey: ['documents'] })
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

/** A retry is a new job: the list grows, and the screen opens the child, not the parent. */
export function useRetryJob() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: api.retryJob,
    onSuccess: (job) => {
      client.setQueryData(queryKeys.job(job.job_id), job)
      void client.invalidateQueries({ queryKey: queryKeys.jobs })
    },
  })
}

/** Rename is an event, not a rewrite: the list and the open dialogue refresh. */
export function useRenameSession(sessionId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (title: string) => api.renameSession(sessionId, title),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.sessions })
      void client.invalidateQueries({ queryKey: queryKeys.session(sessionId) })
    },
  })
}

export function useDeleteSession(sessionId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api.deleteSession(sessionId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.sessions })
    },
  })
}

// --- access -----------------------------------------------------------------
//
// Every key mutation invalidates the list: a rename shows up in it at once, and an
// administrator who renames twice should never see the first name in the second place. The
// secret itself is not cached anywhere - it exists in the mutation result and dies with the
// component that showed it.

export function useKeys(enabled = true) {
  return useQuery({
    queryKey: queryKeys.keys,
    queryFn: api.listKeys,
    enabled,
  })
}

function useInvalidateAccess() {
  const client = useQueryClient()
  return () => {
    void client.invalidateQueries({ queryKey: queryKeys.keys })
  }
}

export function useCreateKey() {
  const invalidate = useInvalidateAccess()
  return useMutation({
    mutationFn: (body: CreateKeyRequest) => api.createKey(body),
    onSuccess: invalidate,
  })
}

export function useUpdateKey() {
  const invalidate = useInvalidateAccess()
  return useMutation({
    mutationFn: (input: { keyId: string; body: UpdateKeyRequest }) =>
      api.updateKey(input.keyId, input.body),
    onSuccess: invalidate,
  })
}

export function useRotateKey() {
  const invalidate = useInvalidateAccess()
  return useMutation({
    mutationFn: (keyId: string) => api.rotateKey(keyId),
    onSuccess: invalidate,
  })
}

export function useRevokeKey() {
  const invalidate = useInvalidateAccess()
  return useMutation({
    mutationFn: (keyId: string) => api.revokeKey(keyId),
    onSuccess: invalidate,
  })
}
