/**
 * One SSE stream, split into the three things a stream is.
 *
 * `parse` turns bytes into frames, `events` turns a frame into a typed event, `transport`
 * owns the request and the reader. The split matters at the parser: a chunk boundary can
 * fall in the middle of `event:` or `data:`, and that rule deserves a test of its own.
 * `EventSource` cannot attach `Authorization` (ADR-0034), so the transport is a plain
 * `fetch` over `response.body`.
 */

export type RawEvent = { event: string; data: string }

/** One SSE frame, or `null` when the frame carries no data (a comment or a heartbeat). */
export function parseFrame(raw: string): RawEvent | null {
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
