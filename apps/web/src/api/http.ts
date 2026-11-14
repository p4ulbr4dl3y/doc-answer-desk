/**
 * The transport every data module shares: one `openapi-fetch` client, one error envelope.
 *
 * `openapi-fetch` builds requests from the generated types, so a renamed field is a
 * compile error. This module adds the two things the schema cannot say: the bearer token
 * and the error envelope, which becomes a single `ApiError` with `code` and `status`.
 * It is separate from `client.ts` so the endpoint list stays a list.
 */

import createClient from 'openapi-fetch'

import { Cancelled, isAbort, toApiError, toNetworkError } from '@/lib/errors'
import { getToken, setToken } from '@/lib/token'

import type { paths } from './schema'

export type WireResult<T> = {
  data?: T
  error?: unknown
  response: Response
}

/** The one client: every data module sends through it, so auth is applied once. */
export const client = createClient<paths>({ baseUrl: '' })

client.use({
  onRequest({ request }) {
    const token = getToken()
    if (token && !request.headers.has('Authorization')) {
      request.headers.set('Authorization', `Bearer ${token}`)
    }
    return request
  },
  onResponse({ request, response }) {
    // A rejected token is not a transient failure: drop it so the gate asks for another
    // one instead of replaying a dead credential on every screen. A probe with some other
    // candidate must not evict the token that is already stored and still works.
    if (
      response.status === 401 &&
      request.headers.get('Authorization') === `Bearer ${getToken()}`
    ) {
      setToken(null)
    }
    return response
  },
})

/** The envelope every endpoint shares: a typed answer, or one `ApiError` (see below). */
export async function send<T>(call: Promise<WireResult<T>>): Promise<T> {
  let result: WireResult<T>
  try {
    result = await call
  } catch (cause) {
    // A cancelled request is a user decision, not a broken connection.
    if (isAbort(cause)) throw new Cancelled()
    throw toNetworkError(cause)
  }
  const { data, error, response } = result
  if (response.ok && data !== undefined) return data
  throw toApiError(response.status, error, response.headers.get('x-request-id'))
}

/**
 * `send` treats "ok but no body" as a failure because every GET answers with JSON.
 * A removal answers `204`, so it needs its own check instead of a parsed value.
 */
export async function sendNoContent(call: Promise<WireResult<unknown>>): Promise<void> {
  let result: WireResult<unknown>
  try {
    result = await call
  } catch (cause) {
    if (isAbort(cause)) throw new Cancelled()
    throw toNetworkError(cause)
  }
  if (result.response.ok) return
  throw toApiError(
    result.response.status,
    result.error,
    result.response.headers.get('x-request-id'),
  )
}
