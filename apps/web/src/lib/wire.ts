/**
 * The tokens and bounds the API closes, generated from the Python that owns them.
 *
 * Do not edit: `make ui-types` writes this file from `scripts/export_wire_vocab.py`, and
 * `make ui-check` fails when the committed copy is stale. See ADR-0077.
 *
 * It lives in `lib/` and not in `api/` because it is not network code: it is a table of
 * tokens and numbers, and `lib` is where a screen looks for a fact it must not restate.
 *
 * A screen reads this instead of restating a list: a token the server accepts and the web
 * does not know is the difference between a feature and a broken switch, and the OpenAPI
 * schema cannot express it - `IngestKind` and `KNOWN_SCOPES` are closed sets in code, and
 * `Block.type` is a free `string` on the stored-page route.
 *
 * Display words are not here. A Russian sentence is the adapter's (`src/lib`); this module
 * answers only "which tokens exist" and "how far may a number go".
 */

/** `BlockType` (core): what OCR may call a block on the wire. */
// prettier-ignore
export const BLOCK_TYPES = [
  'text',
  'title',
  'table',
  'figure',
  'formula',
  'list',
  'header',
  'footer',
  'page_number',
  'footnote',
  'caption',
  'other',
] as const

/** `StepKind` (core): every move a turn reports, in vocabulary order. */
// prettier-ignore
export const STEP_KINDS = [
  'retrieve',
  'tool_search',
  'rerank',
  'generate',
  'escalate',
] as const

/** `ScoreKind` (core): how a hit was scored; two kinds are never compared. */
// prettier-ignore
export const SCORE_KINDS = [
  'cosine',
  'lexical',
  'bm25',
  'rrf',
  'rerank',
  'other',
] as const

/** `SourceKind` (core): how bytes entered the index; `''` means it was not recorded. */
// prettier-ignore
export const SOURCE_KINDS = [
  '',
  'connector',
  'upload',
  'path',
] as const

/** `TitleSource` (core): whose name is on the document; `''` means neither. */
// prettier-ignore
export const TITLE_SOURCES = [
  '',
  'uploader',
  'ocr',
] as const

/** `IngestStage` (core): the step an ingest is about to run. */
// prettier-ignore
export const INGEST_STAGES = [
  'ocr',
  'chunking',
  'embedding',
  'indexing',
] as const

/** `IngestNoticeKind` (core): why an ingest departed from the plain path. */
// prettier-ignore
export const INGEST_NOTICE_KINDS = [
  'kept_corrected',
  'applied_corrections',
  'stale_corrections',
] as const

/** `STAGE_KINDS` (core): the ports a spec may compose, in composition order. */
// prettier-ignore
export const STAGE_PORTS = [
  'connector',
  'ocr',
  'chunker',
  'embedder',
  'store',
  'retriever',
  'reranker',
  'answerer',
] as const

/** `CAPABILITY_PORTS` (core): ports a stage may implement but never composes alone. */
// prettier-ignore
export const CAPABILITY_PORTS = [
  'lexical',
] as const

/** `IngestKind` (services): what a job on the queue can be; a turn is not one of them. */
// prettier-ignore
export const INGEST_KINDS = [
  'upload',
  'sources',
  'paths',
  'corpus',
  'reread',
  'batch',
] as const

/** `JobState` (services): the states a job moves through. */
// prettier-ignore
export const JOB_STATES = [
  'queued',
  'running',
  'done',
  'partial',
  'failed',
  'cancelled',
] as const

/** `DOUBT_ORDER` (lib-layout): why a page is worth a look, worst first. */
// prettier-ignore
export const DOUBT_REASONS = [
  'empty',
  'order',
  'text',
  'boxes',
] as const

/** `KNOWN_SCOPES` (services.keys): every right a key may be granted. */
// prettier-ignore
export const SCOPES = [
  'ask',
  'search',
  'ingest',
  'sessions:read',
  'sessions:write',
  'feedback:read',
  'keys:admin',
] as const

/** `ORIGIN_TOKENS` (services.policy): the origin buckets a corpus filter may name. */
// prettier-ignore
export const ORIGIN_TOKENS = [
  'upload',
  'connector',
  'path',
  'unknown',
] as const

/** `PROVENANCE_ATTRS` (services.policy): `attrs` keys that are the pipeline's, not a reader's. */
// prettier-ignore
export const PROVENANCE_ATTRS = [
  'code_blocks',
  'contrast_stretched',
  'delimiter',
  'deskewed',
  'dpi',
  'dropped_annotations',
  'dropped_blocks',
  'dropped_charts',
  'dropped_comments',
  'dropped_footers',
  'dropped_headers',
  'dropped_hidden_cols',
  'dropped_hidden_rows',
  'dropped_hidden_sheets',
  'dropped_html',
  'dropped_images',
  'dropped_revisions',
  'dropped_scripts',
  'dropped_textboxes',
  'encoding',
  'extra_forks',
  'extractor',
  'formula_cached_missing',
  'formula_cells',
  'frontmatter_keys',
  'mode',
  'ocr',
  'owner',
  'recovered_blocks',
  'retried_truncated_pages',
  'rotated_deg',
  'size',
  'unknown_labels',
  'warnings',
] as const

/** `UPLOAD_MEDIA_TYPES` (lib-storage): the formats an upload may be. */
// prettier-ignore
export const UPLOAD_MEDIA_TYPES = [
  'application/pdf',
  'image/png',
  'image/jpeg',
  'image/webp',
  'image/tiff',
  'image/bmp',
  'image/gif',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  'text/csv',
  'text/markdown',
  'text/html',
  'text/plain',
] as const

/** The bounds every adapter enforces identically: a client prefilters, never guesses. */
export const BOUNDS = {
  /** Comment size. */
  maxFeedbackCommentChars: 2000,
  /** services.policy: the Quality Service's ruling. */
  maxSpecialistAnswerChars: 10000,
  /** services.policy: the paragraph a ruling points at. */
  maxSectionRefChars: 200,
  /** services.policy: the regulation a ruling explains. */
  maxRegulationRefChars: 300,
  /** lib-storage: bytes of one file. */
  maxUploadBytes: 67108864,
  /** services.policy: smallest window. */
  minSearchK: 1,
  /** services.policy: default window. */
  defaultSearchK: 10,
  /** services.policy: widest window. */
  maxSearchK: 50,
  /** services.policy: pool a reranker may see. */
  maxSearchCandidates: 200,
  /** services.policy: one page. */
  defaultPageSize: 50,
  /** services.policy: largest page. */
  maxPageSize: 200,
  /** services.policy: default raster long side. */
  defaultPageMaxSide: 1600,
  /** services.policy: largest raster long side. */
  maxPageMaxSide: 2400,
  /** core.titles: characters in a document name the server accepts. */
  maxTitleLength: 300,
  /** services.policy: characters in a rename the server accepts. */
  maxDocumentTitleChars: 300,
  /** services.journal: characters in a dialogue name. */
  sessionTitleChars: 80,
  /** services.policy: tags one document may carry. */
  maxDocumentAttrs: 32,
  /** services.policy: characters in one tag. */
  maxDocumentAttrChars: 64,
  /** services.policy: documents one filter may name. */
  maxFilterDocuments: 200,
  /** services.keys: lifetime of a key issued without one. */
  defaultKeyTtlDays: 90,
  /** services.keys: the ceiling a deployment may lower; `/info` has the real one. */
  maxKeyTtlDays: 365,
}

/** Server-side patterns a client compiles instead of restating. */
export const PATTERNS = {
  /** packages/session-jsonl: what a session id may be; the client mints some. */
  sessionId: '^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$',
}
