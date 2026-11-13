import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import * as api from '@/api/client'
import { documentKeys, searchKeys } from '@/api/keys'
import { documentRaw } from '@/api/original'
import { rereadDocument, rereadPage } from '@/api/reread'
import type { PageLayoutBody, RereadEffort } from '@/api/types'
import { ApiError } from '@/lib/errors'
import { BOUNDS } from '@/lib/wire'

import { useThoroughReading } from './pipeline'

/** The canonical pages: the document the OCR produced (ADR-0031). */
export function usePages(documentId: string, from?: number, to?: number) {
  return useQuery({
    queryKey: documentKeys.pages(documentId, from, to),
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
    queryKey: documentKeys.review(documentId),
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
      void client.invalidateQueries({ queryKey: documentKeys.pages(documentId) })
      void client.invalidateQueries({ queryKey: documentKeys.review(documentId) })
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
      void client.invalidateQueries({ queryKey: documentKeys.pages(documentId) })
      void client.invalidateQueries({ queryKey: documentKeys.review(documentId) })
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
      void client.invalidateQueries({ queryKey: searchKeys.all })
      void client.invalidateQueries({ queryKey: documentKeys.review(documentId) })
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
  // One page is one call, so there is no choice to offer: where the engine has a thorough
  // reading, a page a person sends back gets it. Its own choice already had its turn, and
  // asking it the same question again returns the same page (ADR-0094).
  const thorough = useThoroughReading()
  return useMutation({
    mutationFn: (index: number) => rereadPage(documentId, index, thorough ? 'thorough' : 'auto'),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: documentKeys.pages(documentId) })
      void client.invalidateQueries({ queryKey: documentKeys.review(documentId) })
      void client.invalidateQueries({ queryKey: searchKeys.all })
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
  return useMutation({
    mutationFn: (effort: RereadEffort) => rereadDocument(documentId, effort),
  })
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
export function usePageImage(
  documentId: string,
  index: number,
  maxSide: number = BOUNDS.defaultPageMaxSide,
) {
  return useQuery({
    queryKey: documentKeys.pageImage(documentId, index, maxSide),
    queryFn: () => api.pageImage(documentId, index, maxSide),
    enabled: documentId.length > 0 && index >= 0,
    // Page bytes are addressed by content hash; the same key can never mean another image.
    staleTime: Infinity,
    gcTime: 10 * 60_000,
  })
}

/**
 * The original file, by request only (ADR-0109).
 *
 * A mutation, not a query: nothing on the screen reads these bytes until a person asks for
 * the file, and a document of forty megabytes must not arrive with the page. What the
 * browser does with the blob is the caller's act, not the data layer's.
 */
export function useDocumentOriginal(documentId: string) {
  return useMutation({ mutationFn: () => documentRaw(documentId) })
}
