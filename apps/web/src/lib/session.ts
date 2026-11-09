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

/** Hide only the journal messages belonging to the completed live turn. */
export function withoutLivePair(
  messages: SessionMessage[],
  live: LiveTurn | null,
): SessionMessage[] {
  if (!live || live.phase !== 'done') return messages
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
  if (live.query !== question.text) return messages
  return messages.slice(0, -2)
}

/** Every fragment a live turn showed, so its citation numbers can open the source. */
export function liveCitations(live: LiveTurn | null): Citation[] {
  if (!live) return []
  const found = live.steps.flatMap((step) => step.hits)
  return [...found, ...(live.answer?.answer.citations ?? [])]
}
