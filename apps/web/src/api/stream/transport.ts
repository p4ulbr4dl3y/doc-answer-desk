import { ApiError, Cancelled, isAbort, toApiError, toNetworkError } from '@/lib/errors'
import { getToken, setToken, subscribeToken } from '@/lib/token'

import type { AskStreamEvent } from './events'
import { toEvent } from './events'
import { parseFrame } from './parse'

export type AskStreamBody = {
  query: string
  session?: string
  documentIds?: string[]
  k?: number
  candidates?: number
  maxPerDocument?: number
  /** `auto` lets the deeper answerer run, and only if the first one refused. */
  escalation?: 'off' | 'auto'
}

async function readError(response: Response): Promise<never> {
  const body: unknown = await response.json().catch(() => null)
  throw toApiError(response.status, body, response.headers.get('x-request-id'))
}

/**
 * One SSE response, read until the server stops sending.
 *
 * `EventSource` cannot attach `Authorization` (ADR-0034), so the transport is a plain
 * `fetch` and a small parser over `response.body`; the parser keeps an unfinished frame in
 * the buffer, because a chunk boundary can fall in the middle of `event:` or `data:`.
 *
 * Both ends of a turn share this: asking opens the turn, attaching watches one that is
 * already running. They differ only in the request they send, so a frame means the same
 * thing to both.
 */
async function* readStream(
  open: (signal: AbortSignal) => Promise<Response>,
  signal?: AbortSignal,
): AsyncGenerator<AskStreamEvent> {
  const token = getToken()
  const controller = new AbortController()
  const abortFromCaller = () => controller.abort()
  if (signal?.aborted) controller.abort()
  else signal?.addEventListener('abort', abortFromCaller, { once: true })
  const unsubscribe = subscribeToken(() => {
    if (getToken() !== token) controller.abort()
  })

  let response: Response
  try {
    response = await open(controller.signal)
  } catch (cause) {
    unsubscribe()
    signal?.removeEventListener('abort', abortFromCaller)
    if (isAbort(cause)) throw new Cancelled()
    throw toNetworkError(cause)
  }
  if (!response.ok) {
    unsubscribe()
    signal?.removeEventListener('abort', abortFromCaller)
    if (response.status === 401 && getToken() === token) {
      // Reuse the ordinary client’s invalidation path: clearing the token aborts every
      // other open stream in this tab as well.
      setToken(null)
    }
    await readError(response)
  }

  const reader = response.body?.getReader()
  if (!reader) {
    unsubscribe()
    signal?.removeEventListener('abort', abortFromCaller)
    throw toNetworkError(new Error('the answer stream has no body'))
  }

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
        if (frame?.event === 'error') {
          const payload: unknown = JSON.parse(frame.data)
          throw toApiError(
            response.status,
            { error: payload },
            response.headers.get('x-request-id'),
          )
        }
        // No frame is a comment, and the only comment the server sends is `keep-alive`:
        // the turn is alive and has nothing to say yet.
        if (!frame) {
          yield { type: 'tick' }
          continue
        }
        const event = toEvent(frame)
        if (event) yield event
      }
    }
    buffer += decoder.decode()
    if (buffer.trim()) {
      const frame = parseFrame(buffer)
      if (frame?.event === 'error') {
        const payload: unknown = JSON.parse(frame.data)
        throw toApiError(response.status, { error: payload }, response.headers.get('x-request-id'))
      }
      if (!frame) yield { type: 'tick' }
      else {
        const event = toEvent(frame)
        if (event) yield event
      }
    }
  } catch (cause) {
    if (isAbort(cause)) throw new Cancelled()
    if (cause instanceof ApiError) throw cause
    throw toNetworkError(cause)
  } finally {
    unsubscribe()
    signal?.removeEventListener('abort', abortFromCaller)
    reader.releaseLock()
  }
}

function authorization(): Record<string, string> {
  const token = getToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

/**
 * Ask one question and yield every event until the final `answer`.
 *
 * The question is made durable by the server before the first frame, so closing this
 * stream stops the viewer, not the turn: `attachStream` picks the same turn up again.
 * The caller owns the `AbortSignal`: aborting is a user decision and surfaces as
 * `Cancelled`, not as a broken connection.
 */
export async function* askStream(
  body: AskStreamBody,
  signal?: AbortSignal,
): AsyncGenerator<AskStreamEvent> {
  yield* readStream(
    (abort) =>
      fetch('/v1/ask/stream', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream',
          ...authorization(),
        },
        signal: abort,
        body: JSON.stringify({
          query: body.query,
          session: body.session ?? null,
          document_ids: body.documentIds ?? [],
          k: body.k ?? null,
          candidates: body.candidates ?? null,
          max_per_document: body.maxPerDocument ?? null,
          escalation: body.escalation ?? 'off',
        }),
      }),
    signal,
  )
}

/**
 * Watch the turn a dialogue is still waiting for, without asking again.
 *
 * `404` means nothing is in flight: the answer is either already in the journal or the
 * turn ended and was closed there. That is not an error to show, it is an answer to the
 * question "is anything running?".
 */
export async function* attachStream(
  session: string,
  signal?: AbortSignal,
): AsyncGenerator<AskStreamEvent> {
  yield* readStream(
    (abort) =>
      fetch(`/v1/ask/stream?session=${encodeURIComponent(session)}`, {
        headers: { Accept: 'text/event-stream', ...authorization() },
        signal: abort,
      }),
    signal,
  )
}
