import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError, Cancelled } from '@/lib/errors'
import { setToken } from '@/lib/token'

import { askStream } from './stream'

/** Chunks as the wire delivers them: a frame may be split anywhere, even mid-token. */
function bodyOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  })
}

function responseOf(body: ReadableStream<Uint8Array>, init: ResponseInit = {}): Response {
  return new Response(body, { status: 200, ...init })
}

function stubFetch(response: Response) {
  const fetchMock = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

async function collect(signal?: AbortSignal) {
  const events = []
  for await (const event of askStream({ query: 'сроки оплаты' }, signal)) events.push(event)
  return events
}

afterEach(() => {
  vi.unstubAllGlobals()
  setToken(null)
})

describe('askStream', () => {
  it('reassembles frames split across chunks and ends at the whole answer', async () => {
    const fetchMock = stubFetch(
      responseOf(
        bodyOf([
          'event: step\r\ndata: {"step":1,"kind":"retrieve","query":"опла',
          'та"}\r\n\r\n',
          ': keep-alive\r\n\r\n',
          'event: hits\r\ndata: {"step":1,"kind":"retrieve","hits":[],"duration_ms":12}\r\n\r\n',
          'event: delta\r\ndata: {"text":"Оплата "}\r\n\r\nevent: delta\r\ndata: {"text":"30 дней"}\r\n\r\n',
          'event: answer\r\ndata: {"answer":{"text":"Оплата 30 дней","citations":[]},"session":"s1"}',
        ]),
      ),
    )

    const events = await collect()

    expect(events).toEqual([
      { type: 'step', step: 1, kind: 'retrieve', query: 'оплата' },
      // The keep-alive comment between the two: no data to read, but the turn is alive.
      { type: 'tick' },
      { type: 'hits', step: 1, kind: 'retrieve', query: '', durationMs: 12, hits: [] },
      { type: 'delta', text: 'Оплата ' },
      { type: 'delta', text: '30 дней' },
      {
        type: 'answer',
        response: { answer: { text: 'Оплата 30 дней', citations: [] }, session: 's1' },
      },
    ])
    expect(fetchMock).toHaveBeenCalledWith(
      '/v1/ask/stream',
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('reports a keep-alive comment as liveness, not as a frame to read', async () => {
    stubFetch(responseOf(bodyOf([': keep-alive\r\n\r\n', ': keep-alive\r\n\r\n'])))

    const events = await collect()

    expect(events).toEqual([{ type: 'tick' }, { type: 'tick' }])
  })

  it('skips frames it cannot read instead of failing the turn', async () => {
    stubFetch(
      responseOf(
        bodyOf([
          'event: delta\ndata: not json\n\n',
          'event: unknown\ndata: {"text":"ignored"}\n\n',
          'event: delta\ndata: {"text":"виден"}\n\n',
        ]),
      ),
    )

    const events = await collect()

    expect(events).toEqual([{ type: 'delta', text: 'виден' }])
  })

  it('reports a refused stream as the API error it is', async () => {
    stubFetch(
      new Response(JSON.stringify({ error: { code: 'Forbidden', message: 'нет права' } }), {
        status: 403,
        headers: { 'x-request-id': 'req-1' },
      }),
    )

    const failure = await askStream({ query: 'вопрос' })
      .next()
      .catch((cause: unknown) => cause)

    expect(failure).toBeInstanceOf(ApiError)
    expect(failure).toMatchObject({ code: 'Forbidden', status: 403, requestId: 'req-1' })
  })

  it('keeps the request id for an error frame after the stream started', async () => {
    stubFetch(
      responseOf(
        bodyOf(['event: error\ndata: {"code":"TransientError","message":"private"}\n\n']),
        { headers: { 'x-request-id': '1234567890abcdef' } },
      ),
    )
    const failure = await askStream({ query: 'вопрос' })
      .next()
      .catch((cause: unknown) => cause)
    expect(failure).toBeInstanceOf(ApiError)
    expect(failure).toMatchObject({
      code: 'TransientError',
      status: 200,
      requestId: '1234567890abcdef',
    })
  })

  it('closes an active SSE stream when its bearer is invalidated', async () => {
    setToken('stream-key')
    const fetchMock = vi.fn((_url: string, init?: RequestInit) =>
      Promise.resolve(
        new Response(
          new ReadableStream<Uint8Array>({
            start(stream) {
              stream.enqueue(new TextEncoder().encode('event: delta\ndata: {"text":"на"}\n\n'))
              init?.signal?.addEventListener('abort', () => {
                stream.error(new DOMException('The operation was aborted.', 'AbortError'))
              })
            },
          }),
          { status: 200 },
        ),
      ),
    )
    vi.stubGlobal('fetch', fetchMock)
    const stream = askStream({ query: 'вопрос' })
    expect((await stream.next()).value).toEqual({ type: 'delta', text: 'на' })

    setToken(null)

    await expect(stream.next()).rejects.toBeInstanceOf(Cancelled)
  })

  it('turns an abort into Cancelled, not into a transport failure', async () => {
    const controller = new AbortController()
    stubFetch(
      responseOf(
        new ReadableStream<Uint8Array>({
          start(stream) {
            stream.enqueue(new TextEncoder().encode('event: delta\ndata: {"text":"на"}\n\n'))
            controller.signal.addEventListener('abort', () => {
              stream.error(new DOMException('The operation was aborted.', 'AbortError'))
            })
          },
        }),
      ),
    )

    const stream = askStream({ query: 'вопрос' }, controller.signal)
    const first = await stream.next()
    expect(first.value).toEqual({ type: 'delta', text: 'на' })

    controller.abort()

    await expect(stream.next()).rejects.toBeInstanceOf(Cancelled)
  })
})
