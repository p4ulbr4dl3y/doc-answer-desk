import type { AskResponse, Citation } from '@/api/types'

import type { RawEvent } from './parse'

export type StepKind = 'retrieve' | 'tool_search' | 'rerank' | 'generate'

export type AskStreamEvent =
  | { type: 'step'; step: number; kind: StepKind; query: string }
  | {
      type: 'hits'
      step: number
      kind: StepKind
      query: string
      durationMs: number
      hits: Citation[]
    }
  | { type: 'delta'; text: string }
  | { type: 'answer'; response: AskResponse }

const STEP_KINDS: readonly StepKind[] = ['retrieve', 'tool_search', 'rerank', 'generate']

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isStepKind(value: unknown): value is StepKind {
  return typeof value === 'string' && (STEP_KINDS as readonly string[]).includes(value)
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
    if (typeof step !== 'number' || !isStepKind(kind)) return null
    return { type: 'step', step, kind, query: typeof query === 'string' ? query : '' }
  }
  if (raw.event === 'hits') {
    const { step, kind, query, duration_ms: durationMs, hits } = payload
    if (typeof step !== 'number' || !isStepKind(kind)) return null
    if (hits !== undefined && (!Array.isArray(hits) || !hits.every(isCitation))) return null
    return {
      type: 'hits',
      step,
      kind,
      query: typeof query === 'string' ? query : '',
      durationMs: typeof durationMs === 'number' ? durationMs : 0,
      hits: hits ?? [],
    }
  }
  if (raw.event === 'delta') {
    return typeof payload.text === 'string' ? { type: 'delta', text: payload.text } : null
  }
  if (raw.event === 'answer') {
    return isAskResponse(payload) ? { type: 'answer', response: payload } : null
  }
  return null
}

export { toEvent }
