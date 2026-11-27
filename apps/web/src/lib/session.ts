import type { LiveTurn } from '@/api/queries'
import type { Citation, SessionMessage } from '@/api/types'

import { toApiError, toNetworkError } from '@/lib/errors'
import { getToken, setToken } from '@/lib/token'

const CSRF_HEADER = 'X-Ocrrag-CSRF'
let restorePromise: Promise<void> | null = null

async function csrfToken(): Promise<string> {
  let response: Response
  try {
    response = await fetch('/v1/auth/csrf', { credentials: 'same-origin' })
  } catch (cause) {
    throw toNetworkError(cause)
  }
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null)
    throw toApiError(response.status, body, response.headers.get('x-request-id'))
  }
  const body: unknown = await response.json().catch(() => null)
  const token = (body as { csrf_token?: unknown } | null)?.csrf_token
  if (typeof token !== 'string' || token.length === 0) {
    throw toNetworkError(new Error('CSRF endpoint returned no token'))
  }
  return token
}

/** Exchange a valid key for an HttpOnly session cookie and receive its in-memory bearer. */
export async function refreshSession(candidate?: string): Promise<string | null> {
  const csrf = await csrfToken()
  const headers: Record<string, string> = { [CSRF_HEADER]: csrf }
  if (candidate) headers.Authorization = `Bearer ${candidate}`

  let response: Response
  try {
    response = await fetch('/v1/auth/refresh', {
      method: 'POST',
      credentials: 'same-origin',
      headers,
    })
  } catch (cause) {
    throw toNetworkError(cause)
  }
  if (response.status === 401) return null
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null)
    throw toApiError(response.status, body, response.headers.get('x-request-id'))
  }
  const body: unknown = await response.json().catch(() => null)
  const token = (body as { access_token?: unknown } | null)?.access_token
  if (typeof token !== 'string' || token.length === 0) {
    throw toNetworkError(new Error('refresh endpoint returned no access token'))
  }
  return token
}

/** How long a sign-out waits for the server before leaving anyway. */
const SIGN_OUT_TIMEOUT_MS = 5_000

/**
 * Ends the browser session on the server: the refresh cookie is HttpOnly, so only the
 * server can expire it. Without this call "sign out" forgot the key in memory and the next
 * page load traded the cookie for the same key again.
 *
 * The CSRF cookie is dropped here as well, whatever the server said: `restoreSession` only
 * tries when it is present, so a sign-out that could not reach the server still does not
 * sign the reader back in on reload. Returns whether the server confirmed.
 */
export async function endSession(): Promise<boolean> {
  let confirmed = false
  try {
    const response = await fetch('/v1/auth/logout', {
      method: 'POST',
      credentials: 'same-origin',
      signal: AbortSignal.timeout(SIGN_OUT_TIMEOUT_MS),
    })
    confirmed = response.ok
  } catch {
    // Offline or timed out: leaving must not depend on the network.
  }
  if (typeof document !== 'undefined') document.cookie = 'ocrrag.csrf=; Path=/; Max-Age=0'
  return confirmed
}

/** Called by the `/me` query before its first request, so reload restores the gate first. */
function hasCsrfCookie(): boolean {
  if (typeof document === 'undefined') return false
  return document.cookie.split(';').some((part) => part.trim().startsWith('ocrrag.csrf='))
}

export function restoreSession(): Promise<void> {
  if (getToken() || !hasCsrfCookie()) return Promise.resolve()
  if (restorePromise) return restorePromise
  restorePromise = refreshSession()
    .then((token) => {
      if (token) setToken(token)
    })
    .finally(() => {
      restorePromise = null
    })
  return restorePromise
}

/** Validate the cookie periodically so a revoked key clears memory and closes active SSE. */
export function startSessionMonitor(): () => void {
  const timer = window.setInterval(() => {
    if (!getToken()) return
    void refreshSession()
      .then((token) => {
        if (!token) {
          setToken(null)
        } else if (token !== getToken()) {
          setToken(token)
        }
      })
      .catch(() => {
        // A network outage is not evidence of revocation; normal API retries report it.
      })
  }, 60_000)
  return () => window.clearInterval(timer)
}

/** The journal's question and the live query name the same turn. */
export function sameQuestion(text: string, query: string): boolean {
  const normalize = (value: string) => value.trim().replace(/\s+/g, ' ')
  return normalize(text) === normalize(query)
}

/** Hide only the journal messages belonging to the live turn. */
export function withoutLivePair(
  messages: SessionMessage[],
  live: LiveTurn | null,
): SessionMessage[] {
  if (!live) return messages
  if (live.phase !== 'done') {
    // The journal is written before the answer: `ChatService.ask` appends the
    // question first, so a refetch mid-stream already carries the question the
    // live turn is showing, and the screen would print it twice. Only an
    // unanswered tail question can be this turn's: a question with an answer
    // after it belongs to a finished turn, and a refetch that landed before the
    // journal write must not hide it.
    let questionAt = -1
    let answerAt = -1
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      const message = messages[index]
      if (!message) continue
      if (message.role === 'user' && questionAt < 0) questionAt = index
      if (message.role === 'assistant' && answerAt < 0) answerAt = index
      if (questionAt >= 0 && answerAt >= 0) break
    }
    if (questionAt < 0 || questionAt < answerAt) return messages
    const question = messages[questionAt]
    if (!question || !sameQuestion(question.text, live.query)) return messages
    return messages.filter((_, index) => index !== questionAt)
  }
  if (live.messageSeq > 0) {
    const index = messages.findIndex(
      (message) => message.seq === live.messageSeq && message.role === 'assistant',
    )
    if (index < 0) return messages
    // New servers identify both records, even when concurrent turns interleave. For a
    // server that supplies only the assistant ID, use the preceding dialogue question.
    const preceding = messages[index - 1]
    const questionSeq = live.questionSeq || (preceding?.role === 'user' ? preceding.seq : 0)
    return messages.filter(
      (message) => message.seq !== live.messageSeq && message.seq !== questionSeq,
    )
  }
  // Compatibility with servers predating message_seq.
  const answer = messages.at(-1)
  const question = messages.at(-2)
  if (answer?.role !== 'assistant' || question?.role !== 'user') return messages
  if (!sameQuestion(question.text, live.query)) return messages
  return messages.slice(0, -2)
}

/**
 * The ending a stop gives a turn.
 *
 * A turn that already answered is finished news: calling it stopped would hide the answer
 * under «Ответ остановлен» and print its question a second time, because the journal pair
 * is only hidden while the turn in hand is still its answer.
 */
export function stoppedTurn(prev: LiveTurn): LiveTurn {
  return prev.phase === 'done' ? prev : { ...prev, phase: 'stopped' }
}

/** Every fragment a live turn showed, so its citation numbers can open the source. */
export function liveCitations(live: LiveTurn | null): Citation[] {
  if (!live) return []
  const found = live.steps.flatMap((step) => step.hits)
  return [...found, ...(live.answer?.answer.citations ?? [])]
}
