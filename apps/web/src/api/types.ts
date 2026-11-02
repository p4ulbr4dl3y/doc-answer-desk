/** Names for the generated wire types, so screens import a noun rather than a path. */

import type { components } from './schema'

export type Answer = components['schemas']['Answer']
export type AskResponse = components['schemas']['AskResponse']
export type ChunksResponse = components['schemas']['ChunksResponse']
export type Citation = components['schemas']['Citation']
export type DocumentChunk = components['schemas']['DocumentChunk']
export type DeleteReport = components['schemas']['DeleteReport']
export type DocumentInfo = components['schemas']['DocumentInfo']
export type DocumentMetaRequest = components['schemas']['DocumentMetaRequest']
export type DocumentsResponse = components['schemas']['DocumentsResponse']
export type IngestAccepted = components['schemas']['IngestAccepted']
export type IngestReport = components['schemas']['IngestReport']
export type JobFailure = components['schemas']['JobFailure']
export type JobKind = components['schemas']['JobKind']
export type JobState = components['schemas']['JobState']
export type AuditEvent = components['schemas']['AuditEventResponse']
export type CreatedKey = components['schemas']['CreatedKeyResponse']
export type CreateKeyRequest = components['schemas']['CreateKeyRequest']
export type JobStatus = components['schemas']['JobStatus']
export type KeyAudit = components['schemas']['KeyAuditResponse']
export type KeysResponse = components['schemas']['KeysResponse']
export type KeyUsage = components['schemas']['KeyUsageResponse']
export type KeyView = components['schemas']['KeyView']
export type UpdateKeyRequest = components['schemas']['UpdateKeyRequest']
export type JobsResponse = components['schemas']['JobsResponse']
export type MeResponse = components['schemas']['MeResponse']
export type PagesResponse = components['schemas']['PagesResponse']
export type Page = components['schemas']['PageResponse']
export type PageBlock = components['schemas']['BlockResponse']
export type PageTable = components['schemas']['TableResponse']
export type PageRow = components['schemas']['RowResponse']
export type PageCell = components['schemas']['CellResponse']
export type PipelineInfo = components['schemas']['PipelineInfo']
export type ScanReport = components['schemas']['ScanReport']
export type SourceChange = components['schemas']['SourceChange']
export type SearchHit = components['schemas']['SearchHit']
export type SearchResponse = components['schemas']['SearchResponse']
export type SessionDetail = components['schemas']['SessionDetail']
export type SessionInfo = components['schemas']['SessionInfo']
export type SessionMessage = components['schemas']['SessionMessage']
export type SessionsResponse = components['schemas']['SessionsResponse']
export type SourceInfo = components['schemas']['SourceInfo']
export type SourcesResponse = components['schemas']['SourcesResponse']

/**
 * The correction routes, hand-written until `make ui-types` regenerates `schema.d.ts`.
 *
 * They are described here rather than guessed at the call site, so the day the schema
 * catches up is a day of deleting this block and pointing the names at `components`.
 */
export type Doubt = 'empty' | 'order' | 'text' | 'boxes'

/**
 * One page the server says is worth a reader, with the revision a write must echo.
 *
 * `revision` 0 is the machine's reading; anything higher is a person's, which is why there is
 * no separate `corrected` flag — one fact, one field.
 */
/** What re-chunking one document wrote: the count is a confirmation, not a promise. */
export type ReindexReport = { namespace: string; document_id: string; chunks: number }

export type CorrectionPage = {
  index: number
  reasons: Doubt[]
  words: string
  note: string
  revision: number
}

export type DocumentReview = {
  namespace: string
  document_id: string
  pages: CorrectionPage[]
  checked: number
  corrected: number
}

/** What the server says a page is now; `reindex_required` is the cost of the write. */
export type PageLayout = {
  index: number
  revision: number
  blocks: number
  reindex_required: boolean
  author: string
}

/** A whole page, not a patch: re-recognition renumbers blocks, so a diff would not apply. */
export type PageLayoutBody = {
  page: Page
  expected_revision: number
  machine_hash?: string
}
