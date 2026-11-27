// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { sessionKeys } from '@/api/keys'
import { ApiError } from '@/lib/errors'
import type { AskStreamEvent } from '@/api/stream'
import { useLiveAsk } from '@/api/queries/sessions'

/** The stream is driven by the test, one event at a time: the states between the frames
 * are the point, and a generator that runs to the end never shows them. */
const stream = vi.hoisted(() => ({
  events: [] as unknown[],
  gate: null as null | (() => void),
  /** Which door the stream was opened through: asking, or joining a turn already running. */
  opened: [] as string[],
  /** The status the server answers the stream with, when the test wants a refusal. */
  status: 200 as number,
  /** Dialogues whose turn the tab asked the server to stop. */
  stopped: [] as string[],
}))

async function* frames() {
  for (const event of stream.events) {
    // Hand the test a way to let exactly this event through; the next one waits its turn.
    await new Promise<void>((resolve) => {
      stream.gate = resolve
    })
    yield event as AskStreamEvent
  }
}

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  stopTurn: async (session: string) => {
    stream.stopped.push(session)
    return { cancelled: true }
  },
}))

vi.mock('@/api/stream', () => ({
  askStream: async function* () {
    stream.opened.push('ask')
    if (stream.status !== 200)
      throw new ApiError('nope', { code: 'NotFound', status: stream.status })
    yield* frames()
  },
  attachStream: async function* () {
    stream.opened.push('attach')
    if (stream.status !== 200)
      throw new ApiError('nope', { code: 'NotFound', status: stream.status })
    yield* frames()
  },
}))

function freshClient(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } })
}

function wrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>
  }
}

/** Let the generator produce the next event and React apply what it wrote. */
async function nextEvent() {
  await act(async () => {
    const resolve = stream.gate
    stream.gate = null
    resolve?.()
    for (let turn = 0; turn < 20; turn += 1) await Promise.resolve()
  })
}

/** Let one frame pass: answer text is committed once per frame, not once per chunk. */
async function frame() {
  await act(async () => {
    await new Promise<void>((done) => requestAnimationFrame(() => done()))
  })
}

/**
 * The next event, and the frame it may have asked for: a chunk that arrived is a chunk on
 * screen one frame later, so the state a reader sees is the state after that frame.
 */
async function next() {
  await nextEvent()
  await frame()
}

beforeEach(() => {
  stream.events = []
  stream.gate = null
  stream.opened = []
  stream.status = 200
  stream.stopped = []
})

describe('a deep pass does not glue its answer to the refusal', () => {
  it('empties the preview at the hand-off and keeps the refusal as the fold', async () => {
    stream.events = [
      { type: 'step', step: 1, kind: 'retrieve', query: 'сроки' },
      { type: 'delta', text: 'Договор говорит об оплате, но срока не назначает.' },
      { type: 'step', step: 2, kind: 'escalate', query: 'сроки оплаты' },
      { type: 'delta', text: 'Оплата двумя частями.' },
      {
        type: 'answer',
        response: {
          answer: {
            text: 'Оплата двумя частями.',
            citations: [],
            escalation: {
              answerer: 'deep',
              outcome: 'answered',
              first_refusal: 'Договор говорит об оплате, но срока не назначает.',
              prior_chunks: 4,
              seconds: 42,
              error: '',
            },
          },
          session: 's1',
          message_seq: 5,
          question_seq: 2,
        },
      },
    ]

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(freshClient()) })
    await act(async () => {
      void result.current.ask({ query: 'сроки оплаты', session: 's1', escalation: 'auto' })
    })
    await next()
    await next()
    expect(result.current.live?.text).toBe('Договор говорит об оплате, но срока не назначает.')

    // The hand-off: the refusal leaves the preview, and the second pass starts from zero.
    await next()
    expect(result.current.live?.text).toBe('')
    expect(result.current.live?.firstRefusal).toBe(
      'Договор говорит об оплате, но срока не назначает.',
    )
    expect(result.current.live?.deep).not.toBeNull()

    await next()
    expect(result.current.live?.text).toBe('Оплата двумя частями.')
    await next()
    expect(result.current.live?.messageSeq).toBe(5)
    expect(result.current.live?.questionSeq).toBe(2)
    expect(result.current.live?.phase).toBe('done')
    expect(result.current.live?.text).toBe('Оплата двумя частями.')
  })
})

describe('a stream draws once per frame', () => {
  it('holds a burst of chunks until the frame turns over', async () => {
    stream.events = [
      { type: 'delta', text: 'Опла' },
      { type: 'delta', text: 'та' },
      {
        type: 'answer',
        response: {
          answer: { text: 'Оплата', citations: [] },
          session: 's1',
          message_seq: 1,
          question_seq: 1,
        },
      },
    ]

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(freshClient()) })
    await act(async () => {
      void result.current.ask({ query: 'сроки', session: 's1', escalation: 'auto' })
    })

    // Two chunks arrive inside one frame. Neither is on screen: they are one commit waiting.
    await nextEvent()
    await nextEvent()
    expect(result.current.live?.text).toBe('')

    await frame()
    expect(result.current.live?.text).toBe('Оплата')
  })
})

describe('a stop', () => {
  it('keeps the turn on screen and re-reads the journal that closes it', async () => {
    // A second event keeps the stream open: the stop has to land mid-turn, not after it.
    stream.events = [
      { type: 'delta', text: 'Договор говорит об оплате' },
      { type: 'delta', text: ' двумя частями' },
    ]
    const client = freshClient()
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(client) })
    await act(async () => {
      void result.current.ask({ query: 'сроки оплаты', session: 's1' })
    })
    await nextEvent()

    await act(async () => {
      result.current.cancel()
      for (let turn = 0; turn < 10; turn += 1) await Promise.resolve()
    })

    // The question must not vanish under the reader's hands: the server closes the turn
    // in the journal, and this frozen preview stands in until that record is read back.
    expect(result.current.live?.phase).toBe('stopped')
    expect(result.current.live?.query).toBe('сроки оплаты')
    // Stopping is the server's call: the tab only stops watching.
    expect(stream.stopped).toEqual(['s1'])
    await act(async () => {
      for (let turn = 0; turn < 10; turn += 1) await Promise.resolve()
    })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: sessionKeys.one('s1') })
  })
})

describe('a stop after the answer has arrived', () => {
  it('leaves the answer alone instead of turning it into a stopped turn', async () => {
    stream.events = [
      { type: 'delta', text: 'Оплата двумя частями.' },
      {
        type: 'answer',
        response: {
          answer: { text: 'Оплата двумя частями.', citations: [], escalation: null },
          session: 's1',
          message_seq: 5,
          question_seq: 2,
        },
      },
    ]

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(freshClient()) })
    await act(async () => {
      void result.current.ask({ query: 'сроки оплаты', session: 's1' })
    })
    await next()
    await next()
    expect(result.current.live?.phase).toBe('done')

    await act(async () => {
      result.current.cancel()
      for (let turn = 0; turn < 10; turn += 1) await Promise.resolve()
    })

    // The answer is the record: calling it stopped would hide it under «Ответ остановлен»
    // and print its question a second time, because a live turn that already answered is
    // what keeps the journal pair off the screen.
    expect(result.current.live?.phase).toBe('done')
    expect(result.current.live?.text).toBe('Оплата двумя частями.')
    expect(result.current.live?.answer).not.toBeNull()
  })
})

describe('a retry needs the request that made the turn', () => {
  it('keeps the request this screen asked with', async () => {
    // A second frame keeps the stream open: a stream that ends without an answer is a
    // failure, and the turn would leave the screen.
    stream.events = [{ type: 'delta', text: 'Оплата двумя частями.' }, { type: 'tick' }]
    const body = {
      query: 'сроки оплаты',
      session: 's1',
      documentIds: ['doc-1'],
      k: 5,
      escalation: 'auto' as const,
    }

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(freshClient()) })
    await act(async () => {
      void result.current.ask(body)
    })
    await next()

    // The same request once more, not a rebuilt one: a retry must not quietly change what
    // is being asked.
    expect(result.current.live?.request).toEqual(body)
  })

  it('carries no request for a turn it only joined', async () => {
    stream.events = [{ type: 'delta', text: 'Оплата двумя частями.' }, { type: 'tick' }]

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(freshClient()) })
    await act(async () => {
      void result.current.attach('s1', 'сроки оплаты')
    })
    await next()

    // The journal keeps the question, not the knobs it was asked with. A rebuilt request
    // would answer 409 while the turn it meant to nudge still runs - so there is none.
    expect(result.current.live?.request).toBeNull()
  })
})

describe('a deep pass joined after a reload', () => {
  it('counts from the turn, not from the reload', async () => {
    const askedAt = Date.now() - 42_000
    stream.events = [
      { type: 'step', step: 1, kind: 'retrieve', query: 'сроки оплаты' },
      { type: 'step', step: 2, kind: 'escalate', query: 'сроки оплаты' },
      { type: 'delta', text: 'Оплата двумя частями.' },
      { type: 'tick' },
    ]

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(freshClient()) })
    await act(async () => {
      void result.current.attach('s1', 'сроки оплаты', askedAt)
    })
    await next()
    await next()
    await next()

    // The replay hands the hand-off step over before any text, so nothing starts at the
    // reload: the question's own time is the only floor there is, and it is what keeps the
    // clock from claiming the deep pass began a second ago.
    expect(result.current.live?.deep?.startedAt).toBe(askedAt)
  })
})

describe('a turn joined after a reload', () => {
  it('watches the running answer instead of asking again', async () => {
    stream.events = [
      { type: 'delta', text: 'Оплата двумя частями.' },
      {
        type: 'answer',
        response: {
          answer: { text: 'Оплата двумя частями.', citations: [], escalation: null },
          session: 's1',
          message_seq: 7,
          question_seq: 3,
        },
      },
    ]

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(freshClient()) })
    await act(async () => {
      void result.current.attach('s1', 'сроки оплаты')
    })
    await next()

    // The question is the one already in the dialogue: joining must not re-ask it.
    expect(stream.opened).toEqual(['attach'])
    expect(result.current.live?.query).toBe('сроки оплаты')
    expect(result.current.live?.text).toBe('Оплата двумя частями.')

    await next()
    expect(result.current.live?.phase).toBe('done')
    expect(result.current.live?.messageSeq).toBe(7)
    expect(result.current.error).toBeNull()
  })

  it('counts the wait from the question, not from the reload', async () => {
    const askedAt = Date.now() - 42_000
    stream.events = [
      { type: 'delta', text: 'Ещё пишу.' },
      {
        type: 'answer',
        response: {
          answer: { text: 'Ещё пишу.', citations: [], escalation: null },
          session: 's1',
          message_seq: 7,
          question_seq: 3,
        },
      },
    ]

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(freshClient()) })
    await act(async () => {
      void result.current.attach('s1', 'сроки оплаты', askedAt)
    })
    await next()

    // The screen was closed while this turn ran: the clock is the dialogue's, and a
    // reload that restarted it would claim the answer had only just been started.
    expect(result.current.live?.startedAt).toBe(askedAt)
  })

  it('says nothing when no turn is in flight, and re-reads the journal once', async () => {
    stream.status = 404
    const client = freshClient()
    const invalidate = vi.spyOn(client, 'invalidateQueries')

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(client) })
    await act(async () => {
      await result.current.attach('s1', 'сроки оплаты')
    })

    // Nothing running means the journal is the whole truth: a dismissed stream is not a
    // failed question, and a notice on top of it would invent a problem.
    expect(result.current.live).toBeNull()
    expect(result.current.error).toBeNull()
    expect(result.current.pending).toBe(false)
    // …but the journal may have been read before the turn wrote its ending, and this
    // screen does not poll: one refetch is the difference between the answer and a
    // dialogue that says it never came.
    expect(invalidate).toHaveBeenCalledWith({ queryKey: sessionKeys.one('s1') })
  })
})
