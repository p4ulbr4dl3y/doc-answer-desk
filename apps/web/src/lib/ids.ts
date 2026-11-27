/** Session ids are minted by the client, so the rule comes from the server that stores them. */

import { PATTERNS } from '@/lib/wire'

/**
 * `SESSION_ID_PATTERN` from `packages/session-jsonl`, compiled rather than restated.
 *
 * The pattern used to be written out here and kept honest by a test. A test can be skipped;
 * a value compiled from the same string cannot disagree.
 */
const SESSION_ID = new RegExp(PATTERNS.sessionId)

export function isSessionId(value: string): boolean {
  return SESSION_ID.test(value)
}

export function newSessionId(): string {
  const uuid = globalThis.crypto?.randomUUID?.()
  if (uuid && SESSION_ID.test(uuid)) return uuid
  const fallback = `s-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
  return SESSION_ID.test(fallback) ? fallback : `s-${Date.now().toString(36)}`
}
