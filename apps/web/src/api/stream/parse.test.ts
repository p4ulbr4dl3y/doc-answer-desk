import { describe, expect, it } from 'vitest'

import { parseFrame } from './parse'

describe('parseFrame', () => {
  it('reads an event and joins its data lines', () => {
    expect(parseFrame('event: delta\ndata: {"text":"а"}\ndata: {"text":"б"}')).toEqual({
      event: 'delta',
      data: '{"text":"а"}\n{"text":"б"}',
    })
  })

  it('drops a frame that only carries a comment or a heartbeat', () => {
    expect(parseFrame(': keep-alive')).toBeNull()
    expect(parseFrame('event: ping')).toBeNull()
  })

  it('treats a line without a colon as a field with an empty value', () => {
    expect(parseFrame('data')).toEqual({ event: 'message', data: '' })
  })

  it('accepts both line endings a server or a proxy may send', () => {
    expect(parseFrame('event: step\r\ndata: {}')).toEqual({ event: 'step', data: '{}' })
  })
})
