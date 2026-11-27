/** Names for the generated wire types, so screens import a noun rather than a path. */

import type { components } from './schema'

export type AgentStep = components['schemas']['AgentStepView']
export type Answer = components['schemas']['AnswerView']
export type AskResponse = components['schemas']['AskResponse']
export type ChunksResponse = components['schemas']['ChunksResponse']
export type Citation = components['schemas']['CitationView']
export type AttrFacet = components['schemas']['AttrFacet']
export type DocumentChunk = components['schemas']['DocumentChunk']
export type DeleteReport = components['schemas']['DeleteReport']
export type DocumentFindMatch = components['schemas']['DocumentFindMatch']
export type DocumentFindResult = components['schemas']['DocumentFindResult']
export type DocumentInfo = components['schemas']['DocumentInfo']
export type DocumentFacets = components['schemas']['DocumentFacets']
export type DocumentMetaRequest = components['schemas']['DocumentMetaRequest']
export type DocumentsResponse = components['schemas']['DocumentsResponse']
/** How the second pass ended, when a first answer refused and a deeper one ran after it. */
export type EscalationInfo = components['schemas']['EscalationInfo']
export type IngestAccepted = components['schemas']['IngestAccepted']
export type IngestKind = components['schemas']['IngestKind']
export type IngestReport = components['schemas']['IngestReport']
export type JobErrorCode = components['schemas']['JobErrorCode']
export type JobFailure = components['schemas']['JobFailure']
export type JobState = components['schemas']['JobState']
export type AuditEvent = components['schemas']['AuditEventResponse']
export type CreatedKey = components['schemas']['CreatedKeyResponse']
export type CreateKeyRequest = components['schemas']['CreateKeyRequest']
export type JobStatus = components['schemas']['JobStatus']
export type KeyAudit = components['schemas']['KeyAuditResponse']
export type KeysResponse = components['schemas']['KeysResponse']
export type KeyTtlDays = components['schemas']['KeyTtlDays']
export type KeyUsage = components['schemas']['KeyUsageResponse']
export type KeyView = components['schemas']['KeyView']
export type UpdateKeyRequest = components['schemas']['UpdateKeyRequest']
export type JobsResponse = components['schemas']['JobsResponse']
export type MeResponse = components['schemas']['MeResponse']
export type OutlineEntry = components['schemas']['OutlineEntry']
export type PagesResponse = components['schemas']['PagesResponse']
export type Page = components['schemas']['PageResponse']

/** What a save sends: the page minus the fields the server derives (`text_plain`). */
export type PageEdit = components['schemas']['PageEdit']
export type BlockEdit = components['schemas']['BlockEdit']
export type PageBlock = components['schemas']['BlockResponse']
export type PageTable = components['schemas']['TableResponse']
export type PageRow = components['schemas']['RowResponse']
export type PageCell = components['schemas']['CellResponse']
export type PipelineInfo = components['schemas']['PipelineInfo']
export type ScanReport = components['schemas']['ScanReport']
export type SourceChange = components['schemas']['SourceChange']
export type SearchHit = components['schemas']['SearchHit']
export type SearchResponse = components['schemas']['SearchResponse']
export type SessionDetail = components['schemas']['SessionDetailResponse']
export type SessionInfo = components['schemas']['SessionInfo']
export type SessionMessage = components['schemas']['SessionMessageView']
export type SessionsResponse = components['schemas']['SessionsResponse']
export type SourceInfo = components['schemas']['SourceInfo']
export type SourcesResponse = components['schemas']['SourcesResponse']
export type TableRowView = components['schemas']['TableRowView']
export type TextSpan = components['schemas']['TextSpan']

/**
 * The correction routes, named after the schema the server publishes.
 *
 * `revision` 0 is the machine's reading; anything higher is a person's, which is why there is
 * no separate `corrected` flag — one fact, one field.
 */
export type Doubt = components['schemas']['PageReviewView']['reasons'][number]

/** One page the server says is worth a reader, with the revision a write must echo. */
export type CorrectionPage = components['schemas']['PageReviewView']

export type DocumentReview = components['schemas']['DocumentReview']

/** A page read again: the machine's new reading, already the document's (ADR-0044). */
export type RereadPageReport = components['schemas']['RereadPageReport']
/** How hard a re-read should look: the engine's own choice, or its best reading (ADR-0094). */
export type RereadEffort = 'auto' | 'thorough'
/** How one page got its text: the file's own layer, the quick reading or the thorough one. */
export type PageReading = components['schemas']['PageReading']

/** A rectangle of a page, read but not accepted: text for an editor, not text in the index. */
export type RegionReport = components['schemas']['RegionReport']

/** What re-chunking one document wrote: the count is a confirmation, not a promise. */
export type ReindexReport = components['schemas']['ReindexReport']

/** What the server says a page is now; `reindex_required` is the cost of the write. */
export type OriginFacet = components['schemas']['OriginFacet']
export type PageLayout = components['schemas']['PageLayout']

/** A whole page, not a patch: re-recognition renumbers blocks, so a diff would not apply. */
export type PageLayoutBody = components['schemas']['PageLayoutRequest']

export type FeedbackRequest = components['schemas']['FeedbackRequest']
export type FeedbackRecord = components['schemas']['FeedbackRecord']

export type QualityTicket = components['schemas']['QualityTicket']
export type QualityTicketPage = components['schemas']['QualityTicketPage']
export type QualityTicketCreateRequest = components['schemas']['QualityTicketCreateRequest']
export type QualityTicketResolveRequest = components['schemas']['QualityTicketResolveRequest']
export type TicketStatus = QualityTicket['status']
export type TicketTurn = components['schemas']['TicketTurnView']
