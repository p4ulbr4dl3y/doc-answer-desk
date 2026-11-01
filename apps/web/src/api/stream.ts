/**
 * The answer as it is written: one SSE stream fetched with the bearer token.
 *
 * `EventSource` cannot attach `Authorization` (ADR-0034), so the transport is a plain
 * `fetch` and a small parser over `response.body`. The parser keeps an unfinished frame
 * in the buffer: a chunk boundary can fall in the middle of `event:` or `data:`.
 */

import { Cancelled, isAbort, toApiError, toNetworkError } from '@/lib/errors'
import { getToken } from '@/lib/token'

import type { AskResponse, Citation } from './types'

export type AskStreamBody = {
  query: string
  session?: string
  documentIds?: string[]
  k?: number
  candidates?: number
  maxPerDocument?: number
}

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

type RawEvent = { event: string; data: string }

/** One SSE frame, or `null` when the frame carries no data (a comment or a heartbeat). */
function parseFrame(raw: string): RawEvent | null {
  let event = 'message'
  const data: string[] = []
  for (const line of raw.split(/\r?\n/)) {
    if (!line || line.startsWith(':')) continue
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    let value = colon === -1 ? '' : line.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'event') event = value
    else if (field === 'data') data.push(value)
  }
  if (data.length === 0) return null
  return { event, data: data.join('\n') }
}

function toEvent(raw: RawEvent): AskStreamEvent | null {
  let payload: unknown
  try {
    payload = JSON.parse(raw.data)
  } catch {
    return null
  }
  if (typeof payload !== 'object' || payload === null) return null
  if (raw.event === 'step') {
    const { step, kind, query } = payload as Record<string, unknown>
    if (typeof step !== 'number' || typeof kind !== 'string') return null
    return {
      type: 'step',
      step,
      kind: kind as StepKind,
      query: typeof query === 'string' ? query : '',
    }
  }
  if (raw.event === 'hits') {
    const { step, kind, query, duration_ms: durationMs, hits } = payload as Record<string, unknown>
    if (typeof step !== 'number' || typeof kind !== 'string') return null
    return {
      type: 'hits',
      step,
      kind: kind as StepKind,
      query: typeof query === 'string' ? query : '',
      durationMs: typeof durationMs === 'number' ? durationMs : 0,
      hits: Array.isArray(hits) ? (hits as Citation[]) : [],
    }
  }
  if (raw.event === 'delta') {
    const { text } = payload as Record<string, unknown>
    return typeof text === 'string' ? { type: 'delta', text } : null
  }
  if (raw.event === 'answer') {
    return { type: 'answer', response: payload as AskResponse }
  }
  return null
}

async function readError(response: Response): Promise<never> {
  const body: unknown = await response.json().catch(() => null)
  throw toApiError(response.status, body, response.headers.get('x-request-id'))
}

/**
 * Send one question and yield every event until the final `answer`.
 *
 * The caller owns the `AbortSignal`: aborting is a user decision and surfaces as
 * `Cancelled`, not as a broken connection.
 */
export async function* askStream(
  body: AskStreamBody,
  signal?: AbortSignal,
): AsyncGenerator<AskStreamEvent> {
  const token = getToken()
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
  }
  if (token) headers.Authorization = `Bearer ${token}`

  let response: Response
  try {
    response = await fetch('/ask/stream', {
      method: 'POST',
      headers,
      signal,
      body: JSON.stringify({
        query: body.query,
        session: body.session ?? null,
        document_ids: body.documentIds ?? [],
        k: body.k ?? null,
        candidates: body.candidates ?? null,
        max_per_document: body.maxPerDocument ?? null,
      }),
    })
  } catch (cause) {
    if (isAbort(cause)) throw new Cancelled()
    throw toNetworkError(cause)
  }
  if (!response.ok) await readError(response)

  const reader = response.body?.getReader()
  if (!reader) throw toNetworkError(new Error('the answer stream has no body'))

  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      // Frames end at a blank line; `\r\n` is what the server sends, `\n` is what a
      // proxy may leave behind.
      while (true) {
        const match = /\r?\n\r?\n/.exec(buffer)
        if (!match) break
        const raw = buffer.slice(0, match.index)
        buffer = buffer.slice(match.index + match[0].length)
        const frame = parseFrame(raw)
        const event = frame ? toEvent(frame) : null
        if (event) yield event
      }
    }
    buffer += decoder.decode()
    if (buffer.trim()) {
      const frame = parseFrame(buffer)
      const event = frame ? toEvent(frame) : null
      if (event) yield event
    }
  } catch (cause) {
    if (isAbort(cause)) throw new Cancelled()
    throw toNetworkError(cause)
  } finally {
    reader.releaseLock()
  }
}
