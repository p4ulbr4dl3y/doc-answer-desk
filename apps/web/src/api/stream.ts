/**
 * The answer as it is written: one SSE stream fetched with the bearer token.
 *
 * `EventSource` cannot attach `Authorization` (ADR-0034), so the transport is a plain
 * `fetch` and a small parser over `response.body`. The parser keeps an unfinished frame in
 * the buffer: a chunk boundary can fall in the middle of `event:` or `data:`. The three
 * files split that job: `parse` reads frames, `events` types them, `transport` owns the
 * request.
 */

export { toEvent } from './stream/events'
export type { AskStreamEvent, StepKind } from './stream/events'
export { parseFrame } from './stream/parse'
export type { RawEvent } from './stream/parse'
export { askStream, attachStream } from './stream/transport'
export type { AskStreamBody } from './stream/transport'
