/** Session ids are minted by the client, so the rule from the published schema lives here. */

const SESSION_ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/

export function isSessionId(value: string): boolean {
  return SESSION_ID.test(value)
}

export function newSessionId(): string {
  const uuid = globalThis.crypto?.randomUUID?.()
  if (uuid && SESSION_ID.test(uuid)) return uuid
  const fallback = `s-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
  return SESSION_ID.test(fallback) ? fallback : `s-${Date.now().toString(36)}`
}
