import type { AskResponse, Citation } from '@/api/types'
import type { STEP_KINDS } from '@/lib/wire'

import type { RawEvent } from './parse'

/**
 * Every move a turn can report, in the order the pipeline makes them.
 *
 * The set is the server's `StepKind` (core), generated into `lib/wire.ts`; this file
 * only owns the reading of a frame. `escalate` is the hand-off itself: the first answerer
 * refused, and a second one is taking over. It carries the same step numbering as the moves
 * before it, which is how a screen tells the two passes apart.
 */
export type StepKind = (typeof STEP_KINDS)[number]

export type AskStreamEvent =
  /** `kind` is `string`, not `StepKind`: a plugin may name a move this build has not met. */
  | { type: 'step'; step: number; kind: string; query: string }
  | {
      type: 'hits'
      step: number
      kind: string
      query: string
      durationMs: number
      hits: Citation[]
    }
  | { type: 'delta'; text: string }
  /**
   * The server is still there. It sends `: keep-alive` comments while a long model call
   * runs, and a comment is a frame with no data - nothing a reader can show, but the proof
   * that the turn is alive. Without this event a slow answer looked like a dead one.
   */
  | { type: 'tick' }
  | { type: 'answer'; response: AskResponse }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

/**
 * A step carries a kind, but the kind is not this build's to refuse.
 *
 * An answerer plugin reports the moves it makes; a plugin this build has never seen may
 * report one with a name of its own. Dropping the frame lost the step, its query and its
 * fragments together - the reader saw a turn with no search in it (ADR-0077). The token is
 * kept verbatim: the screen has a neutral word for a move it cannot name, and the journal
 * still holds the exact token for whoever reads it later.
 */
function readStepKind(value: unknown): string | null {
  if (typeof value !== 'string' || value === '') return null
  return value
}

/** A hit is a citation or it is not a hit; the rest of it is text this screen prints. */
function isCitation(value: unknown): value is Citation {
  return (
    isRecord(value) && typeof value.chunk_id === 'string' && typeof value.document_id === 'string'
  )
}

/** The final answer is the truth, so a payload without its text is not an answer. */
function isAskResponse(value: unknown): value is AskResponse {
  if (!isRecord(value) || !isRecord(value.answer)) return false
  const { text, citations } = value.answer
  return typeof text === 'string' && (citations === undefined || Array.isArray(citations))
}

/**
 * One frame as the event the screen knows, or `null` when it is not one.
 *
 * The wire is untyped and the stream is a preview: the journal's `answer` is the truth. So a
 * frame that does not carry what its event name promises is dropped rather than cast — a
 * malformed hit must not become a citation the reader is asked to trust.
 */
function toEvent(raw: RawEvent): AskStreamEvent | null {
  let payload: unknown
  try {
    payload = JSON.parse(raw.data)
  } catch {
    return null
  }
  if (!isRecord(payload)) return null
  if (raw.event === 'step') {
    const { step, kind, query } = payload
    const move = readStepKind(kind)
    if (typeof step !== 'number' || move === null) return null
    return { type: 'step', step, kind: move, query: typeof query === 'string' ? query : '' }
  }
  if (raw.event === 'hits') {
    const { step, kind, query, duration_ms: durationMs, hits } = payload
    const move = readStepKind(kind)
    if (typeof step !== 'number' || move === null) return null
    if (hits !== undefined && (!Array.isArray(hits) || !hits.every(isCitation))) return null
    return {
      type: 'hits',
      step,
      kind: move,
      query: typeof query === 'string' ? query : '',
      durationMs: typeof durationMs === 'number' ? durationMs : 0,
      hits: hits ?? [],
    }
  }
  if (raw.event === 'delta') {
    return typeof payload.text === 'string' ? { type: 'delta', text: payload.text } : null
  }
  if (raw.event === 'answer') {
    if (!isAskResponse(payload)) return null
    // Older streams may omit citations; readers consume an array, never undefined.
    return {
      type: 'answer',
      response: {
        ...payload,
        answer: { ...payload.answer, citations: payload.answer.citations ?? [] },
      },
    }
  }
  return null
}

export { toEvent }
