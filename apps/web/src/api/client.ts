/**
 * The endpoint list: one typed function per route.
 *
 * The transport lives in `./http` — the bearer token and the error envelope are one
 * concern, and this file is the other one: what the API can be asked to do.
 */

import type {
  CreateKeyRequest,
  CreatedKey,
  DeleteReport,
  DocumentFindResult,
  DocumentInfo,
  DocumentReview,
  DocumentMetaRequest,
  IngestAccepted,
  JobStatus,
  KeyAudit,
  KeysResponse,
  KeyView,
  JobsResponse,
  MeResponse,
  PageLayout,
  PageLayoutBody,
  PagesResponse,
  PipelineInfo,
  RegionReport,
  ReindexReport,
  ScanReport,
  SearchResponse,
  SessionDetail,
  SessionInfo,
  SessionsResponse,
  SourcesResponse,
  UpdateKeyRequest,
} from './types'

import { client, send, sendNoContent } from './http'

// Kept here because half the data modules already import the transport by this name.
export { client, send } from './http'

export function me(): Promise<MeResponse> {
  return send(client.GET('/v1/me'))
}

/**
 * Check a candidate token without storing it. `me` cannot take a token argument: react-query
 * passes its own context to the query function, so the probe gets its own name.
 */
export function meWith(token: string): Promise<MeResponse> {
  return send(client.GET('/v1/me', { headers: { Authorization: `Bearer ${token}` } }))
}

export function info(): Promise<PipelineInfo> {
  return send(client.GET('/v1/info'))
}

export function sources(): Promise<SourcesResponse> {
  return send(client.GET('/v1/sources'))
}

/** The canonical document: pages, typed blocks, tables and its own title. */
export function documentPages(
  documentId: string,
  window: {
    from?: number
    to?: number
    includeMarkup?: boolean
    includeOutline?: boolean
  } = {},
): Promise<PagesResponse> {
  return send(
    client.GET('/v1/documents/{document_id}/pages', {
      params: {
        path: { document_id: documentId },
        query: {
          page_from: window.from ?? null,
          page_to: window.to ?? null,
          include_markup: window.includeMarkup,
          include_outline: window.includeOutline,
        },
      },
    }),
  )
}

/** Whole-document substring/stem search across all canonical pages on the server. */
export function documentFind(documentId: string, q: string): Promise<DocumentFindResult> {
  return send(
    client.GET('/v1/documents/{document_id}/find', {
      params: {
        path: { document_id: documentId },
        query: { q },
      },
    }),
  )
}

/**
 * Ranked chunks without the answerer: retrieval answers in milliseconds where `/ask`
 * spends the whole turn budget. `candidates` widens the pool a reranker sees before the
 * result is cut to `k`; `maxPerDocument` trades redundancy for coverage.
 */
export function search(body: {
  query: string
  k?: number
  candidates?: number
  maxPerDocument?: number
  documentIds?: string[]
}): Promise<SearchResponse> {
  return send(
    client.POST('/v1/search', {
      body: {
        query: body.query,
        // Omitted, not filled in: the default window is the server's `DEFAULT_SEARCH_K`,
        // and a client that sent its own copy would keep answering with the old number
        // after the server changed it.
        k: body.k ?? null,
        candidates: body.candidates ?? null,
        max_per_document: body.maxPerDocument ?? null,
        document_ids: body.documentIds ?? [],
      },
    }),
  )
}

export function listSessions(params: {
  before?: string
  limit?: number
  /** The name the list prints, filtered on the server before the cursor. */
  q?: string
}): Promise<SessionsResponse> {
  return send(
    client.GET('/v1/sessions', {
      params: { query: { before: params.before ?? null, limit: params.limit, q: params.q } },
    }),
  )
}

export function sessionDetail(
  sessionId: string,
  params: { before?: number; limit?: number },
): Promise<SessionDetail> {
  return send(
    client.GET('/v1/sessions/{session_id}', {
      params: {
        path: { session_id: sessionId },
        query: { before: params.before ?? null, limit: params.limit },
      },
    }),
  )
}

export function renameSession(sessionId: string, title: string): Promise<SessionInfo> {
  return send(
    client.PATCH('/v1/sessions/{session_id}', {
      params: { path: { session_id: sessionId } },
      body: { title },
    }),
  )
}

export function deleteSession(sessionId: string): Promise<void> {
  return sendNoContent(
    client.DELETE('/v1/sessions/{session_id}', {
      params: { path: { session_id: sessionId } },
    }),
  )
}

/**
 * Stop the turn a dialogue is waiting for. Nothing in flight is not a failure: the answer
 * says that nothing was stopped, which a screen shows without an error envelope.
 */
export function stopTurn(sessionId: string): Promise<{ cancelled: boolean }> {
  return send(client.POST('/v1/ask/stop', { body: { session: sessionId } }))
}

export function jobs(): Promise<JobsResponse> {
  return send(client.GET('/v1/jobs'))
}

export function job(jobId: string): Promise<JobStatus> {
  return send(client.GET('/v1/jobs/{job_id}', { params: { path: { job_id: jobId } } }))
}

/**
 * Stop a queued or running job. A finished job answers 409: the state it reached is the
 * truth, and the client shows that instead of pretending it stopped anything.
 */
export function cancelJob(jobId: string): Promise<JobStatus> {
  return send(client.POST('/v1/jobs/{job_id}/cancel', { params: { path: { job_id: jobId } } }))
}

/**
 * Retry only a failed or partial job's unfinished units. The answer is a new job; the
 * parent stays terminal. A retry already queued or running answers 409.
 */
export function retryJob(jobId: string): Promise<JobStatus> {
  return send(client.POST('/v1/jobs/{job_id}/retry', { params: { path: { job_id: jobId } } }))
}

/**
 * Upload one file; the server decides the media type from the bytes, not the name.
 *
 * The schema types the multipart part as a binary string, so the body object carries the
 * file name and a serializer sends the real `FormData`. `title` is an optional name typed
 * by the uploader; the server normalizes it and ignores an unusable value.
 */
export function uploadDocument(file: File, title: string): Promise<IngestAccepted> {
  const form = new FormData()
  form.append('file', file, file.name)
  const trimmed = title.trim()
  if (trimmed) form.append('title', trimmed)
  return send(
    client.POST('/v1/documents', {
      body: { file: file.name, title: trimmed },
      bodySerializer: () => form,
    }),
  )
}

/**
 * One page as an image. The response is binary, so it is fetched rather than put in an
 * `<img src>`: a browser cannot attach the bearer token to an image request (ADR-0034).
 * The component turns the blob into a URL and revokes it when the page goes away.
 */
export function pageImage(documentId: string, index: number, maxSide: number): Promise<Blob> {
  return send(
    client.GET('/v1/documents/{document_id}/pages/{index}/image', {
      params: {
        path: { document_id: documentId, index },
        query: { max_side: maxSide },
      },
      parseAs: 'blob',
    }),
  )
}

/**
 * Rename a document and set or remove its tags, without re-indexing it.
 *
 * Both fields are optional: an absent one leaves that part alone, `attrs` is a merge and
 * an empty value removes a tag (store@7). The response is the fresh corpus row.
 */
export function updateDocumentMeta(
  documentId: string,
  body: DocumentMetaRequest,
): Promise<DocumentInfo> {
  return send(
    client.PATCH('/v1/documents/{document_id}', {
      params: { path: { document_id: documentId } },
      body,
    }),
  )
}

export function deleteDocument(documentId: string): Promise<DeleteReport> {
  return send(
    client.DELETE('/v1/documents/{document_id}', {
      params: { path: { document_id: documentId } },
    }),
  )
}

/** The pages of one document a person should check, computed by the server. */
export function documentReview(documentId: string): Promise<DocumentReview> {
  return send(
    client.GET('/v1/documents/{document_id}/review', {
      params: { path: { document_id: documentId } },
    }),
  )
}

/**
 * Save one page as the reader reads it.
 *
 * `expected_revision` is the revision the person saw: the server refuses the write if someone
 * else has moved the page since, instead of putting one reading over another.
 */
export function putPageLayout(
  documentId: string,
  index: number,
  body: PageLayoutBody,
): Promise<PageLayout> {
  return send(
    client.PUT('/v1/documents/{document_id}/pages/{index}/layout', {
      params: { path: { document_id: documentId, index } },
      body,
    }),
  )
}

/** Undo a correction: the page the machine read comes back, and says whether it needs a rebuild. */
export function deletePageLayout(
  documentId: string,
  index: number,
  expectedRevision: number,
): Promise<PageLayout> {
  return send(
    client.DELETE('/v1/documents/{document_id}/pages/{index}/layout', {
      params: {
        path: { document_id: documentId, index },
        query: { expected_revision: expectedRevision },
      },
    }),
  )
}

/**
 * Read one rectangle of a page — the figure whose labels nobody read.
 *
 * A `POST` that writes nothing: the text comes back for a person to accept, and it reaches
 * the page only through the save. The box is in the page's own units, not in fractions:
 * fractions move when a page is rendered at another size.
 */
export function recognizeRegion(
  documentId: string,
  index: number,
  box: { x0: number; y0: number; x1: number; y1: number },
): Promise<RegionReport> {
  return send(
    client.POST('/v1/documents/{document_id}/pages/{index}/recognize', {
      params: { path: { document_id: documentId, index } },
      body: { box: [box.x0, box.y0, box.x1, box.y1] },
    }),
  )
}

/**
 * Rebuild one document's chunks from the pages the store holds.
 *
 * The other half of a correction: saving a page changes the page and its citations at once
 * and leaves the chunk rows behind, because re-chunking is a write over the whole document.
 * This is that write, and it is a separate call for the same reason.
 */
export function reindexDocument(documentId: string): Promise<ReindexReport> {
  return send(
    client.POST('/v1/documents/{document_id}/reindex', {
      params: { path: { document_id: documentId } },
    }),
  )
}

/** Compare the connector with the index; nothing is ingested by this call. */
export function scanSources(): Promise<ScanReport> {
  return send(client.POST('/v1/sources/scan'))
}

// --- access -----------------------------------------------------------------
//
// Keys are an administrator's objects. The list, the create call and the two calls that
// destroy a credential are the whole surface; a secret returned by `createKey`/`rotateKey`
// exists only in that response, and there is deliberately no call that reads one back.

export function listKeys(): Promise<KeysResponse> {
  return send(client.GET('/v1/keys'))
}

export function createKey(body: CreateKeyRequest): Promise<CreatedKey> {
  return send(client.POST('/v1/keys', { body }))
}

export function updateKey(keyId: string, body: UpdateKeyRequest): Promise<KeyView> {
  return send(client.PATCH('/v1/keys/{key_id}', { params: { path: { key_id: keyId } }, body }))
}

export function rotateKey(keyId: string): Promise<CreatedKey> {
  return send(client.POST('/v1/keys/{key_id}/rotate', { params: { path: { key_id: keyId } } }))
}

export function revokeKey(keyId: string): Promise<void> {
  return sendNoContent(client.DELETE('/v1/keys/{key_id}', { params: { path: { key_id: keyId } } }))
}

export function keyAudit(): Promise<KeyAudit> {
  return send(client.GET('/v1/keys/audit'))
}
