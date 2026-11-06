/**
 * Query keys, owned by the aggregate that reads them.
 *
 * A key is a cache address, and an address that two modules spell differently is a cache
 * that never hits: one screen writes `['documents', id, 'pages']`, another invalidates
 * `['documents', id]` and believes it covered the first. Each domain therefore owns its
 * factory, and a mutation names the aggregate it moves rather than retyping the shape.
 *
 * `queryKeys` is the aggregate view kept for callers that move across domains (a queue
 * action that refetches sources, a test that stubs the whole map). New code imports the
 * domain object: `documentKeys.pages(id)`, not `queryKeys.pages(id)`.
 */

import type { CorpusSort } from './corpus'

export const meKeys = {
  all: ['me'] as const,
}

export const sourceKeys = {
  all: ['sources'] as const,
}

/** The built pipeline: what it can do, not what the API would accept. */
export const pipelineKeys = {
  all: ['pipeline'] as const,
}

export const jobKeys = {
  all: ['jobs'] as const,
  one: (jobId: string) => ['jobs', jobId] as const,
}

export const documentKeys = {
  all: ['documents'] as const,
  list: (after?: string, limit?: number) => ['documents', after ?? null, limit ?? null] as const,
  /**
   * The filters are part of the address: a corpus narrowed by a chip is a different
   * answer, and caching it under the key of the whole corpus would show a stale list.
   */
  corpus: (q: string, sort: CorpusSort, limit: number, filters = '') =>
    ['documents', 'index', q, sort, limit, filters] as const,
  pages: (documentId: string, from?: number, to?: number) =>
    ['documents', documentId, 'pages', from ?? null, to ?? null] as const,
  review: (documentId: string) => ['documents', documentId, 'review'] as const,
  pageImage: (documentId: string, index: number, maxSide: number) =>
    ['documents', documentId, 'page-image', index, maxSide] as const,
  /**
   * The 64px probe is not the viewer's key: the real page asks for the size it needs, and
   * sharing the address would make one of them read the other's answer.
   */
  rasterProbe: (documentId: string, index: number) => ['page-raster', documentId, index] as const,
}

export const sessionKeys = {
  all: ['sessions'] as const,
  list: (limit: number, q: string) => ['sessions', 'list', limit, q] as const,
  one: (sessionId: string) => ['sessions', sessionId] as const,
}

export const searchKeys = {
  all: ['search'] as const,
  chunk: (params: {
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

export const accessKeys = {
  all: ['keys'] as const,
}

/** The whole map, for callers that move across aggregates. */
export const queryKeys = {
  me: meKeys.all,
  sources: sourceKeys.all,
  jobs: jobKeys.all,
  job: jobKeys.one,
  documents: documentKeys.list,
  corpus: documentKeys.corpus,
  pages: documentKeys.pages,
  review: documentKeys.review,
  pageImage: documentKeys.pageImage,
  keys: accessKeys.all,
  sessions: sessionKeys.all,
  session: sessionKeys.one,
  sessionList: sessionKeys.list,
  search: searchKeys.chunk,
}
