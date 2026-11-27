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

/** A journal page the watchdog reads: only the tail pair matters, the rest is shape. */
function journalPair() {
  const message = (role: 'user' | 'assistant', text: string, seq: number) => ({
    attrs: {},
    body: [],
    citations: [],
    clarify_options: [],
    decision: '' as const,
    fragments_cut: false,
    grounding: 'answerer' as const,
    role,
    seq,
    steps: [],
    text,
    ticket_email_subject: '',
    ticket_email_to: '',
    ticket_id: '',
    ticket_number: '',
  })
  return {
    messages: [
      message('user', 'кто назначает', 1),
      message('assistant', 'Уточните, пожалуйста', 2),
    ],
    next_before: null,
    questions_before: 0,
    session: {
      model: '',
      namespace: '',
      pipeline_hash: '',
      session_id: 's1',
      started_at: '',
      title: 'кто назначает',
    },
  }
}

/** Let one gated event through without waiting for an animation frame. */
async function passOne() {
  await act(async () => {
    const resolve = stream.gate
    stream.gate = null
    resolve?.()
    for (let turn = 0; turn < 20; turn += 1) await Promise.resolve()
  })
}

describe('a stream that never ends', () => {
  it('stands the preview down once the journal holds the answer', async () => {
    vi.useFakeTimers()
    try {
      // The terminal frame never arrives: the second heartbeat keeps the stream open
      // after the first one is let through.
      stream.events = [{ type: 'tick' }, { type: 'tick' }]
      const client = freshClient()
      client.setQueryData(sessionKeys.one('s1'), {
        pages: [journalPair()],
        pageParams: [undefined],
      })

      const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(client) })
      await act(async () => {
        void result.current.ask({ query: 'кто назначает', session: 's1' })
      })
      await passOne()
      expect(result.current.live?.phase).toBe('streaming')

      // Well after any honest turn finished, the journal is re-read: it already holds
      // this turn's answer, so the preview that never heard the ending steps aside.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(25000)
      })
      expect(result.current.live).toBeNull()
      expect(result.current.error).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('leaves a genuinely running turn alone', async () => {
    vi.useFakeTimers()
    try {
      stream.events = [{ type: 'tick' }, { type: 'tick' }]
      const client = freshClient()
      // The journal holds the question but no answer yet: the turn is still running,
      // and clearing its preview would print a notice over a dialogue that is fine.
      const page = journalPair()
      client.setQueryData(sessionKeys.one('s1'), {
        pages: [{ ...page, messages: page.messages.slice(0, 1) }],
        pageParams: [undefined],
      })

      const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(client) })
      await act(async () => {
        void result.current.ask({ query: 'кто назначает', session: 's1' })
      })
      await passOne()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(25000)
      })
      expect(result.current.live?.phase).toBe('streaming')
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('a stream that ends without its terminal frame', () => {
  /** Let the one gated frame through, then wait until the turn settles. */
  async function finish(
    result: { current: { ask: (body: { query: string; session: string }) => Promise<unknown> } },
    query = 'кто назначает',
  ) {
    await act(async () => {
      const asked = result.current.ask({ query, session: 's1' })
      for (let turn = 0; turn < 20; turn += 1) await Promise.resolve()
      const resolve = stream.gate
      stream.gate = null
      resolve?.()
      await asked
    })
  }

  it('shows the journaled answer instead of a notice', async () => {
    // The terminal frame was lost, but the turn landed: the journal already holds it.
    stream.events = [{ type: 'tick' }]
    const client = freshClient()
    client.setQueryData(sessionKeys.one('s1'), {
      pages: [journalPair()],
      pageParams: [undefined],
    })

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(client) })
    await finish(result)

    // No live preview and no error: the journal pair below is the whole truth.
    expect(result.current.live).toBeNull()
    expect(result.current.error).toBeNull()
  })

  it('keeps the notice when the journal has no answer', async () => {    stream.events = [{ type: 'tick' }]
    const client = freshClient()
    // The question is journaled but the turn produced nothing: the ending is a real
    // failure, and the screen must say so.
    const page = journalPair()
    client.setQueryData(sessionKeys.one('s1'), {
      pages: [{ ...page, messages: page.messages.slice(0, 1) }],
      pageParams: [undefined],
    })

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(client) })
    await finish(result)

    expect(result.current.live).toBeNull()
    expect(result.current.error).toMatchObject({ code: 'StreamEnded' })
  })

  it('re-reads the new dialogue after answering without a session', async () => {
    // A turn asked from a blank page comes back with its new id in the answer: the
    // detail query that just mounted under that id is the one that must re-read,
    // or it keeps the question it mounted with under a stale notice.
    stream.events = [
      {
        type: 'answer',
        response: {
          answer: { text: 'Уточните, пожалуйста', citations: [] },
          session: 'fresh',
          message_seq: 0,
          question_seq: 0,
        },
      },
    ]
    const client = freshClient()
    const invalidate = vi.spyOn(client, 'invalidateQueries')

    const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(client) })
    await act(async () => {
      void result.current.ask({ query: 'кто назначает' })
    })
    await passOne()

    expect(invalidate).toHaveBeenCalledWith({ queryKey: sessionKeys.one('fresh') })
  })
})

describe('a stream that ends with its terminal frame in hand', () => {
  it('does not touch a turn that already heard its ending', async () => {
    vi.useFakeTimers()
    try {
      stream.events = [
        {
          type: 'answer',
          response: {
            answer: { text: 'Уточните, пожалуйста', citations: [] },
            session: 's1',
            message_seq: 0,
            question_seq: 0,
          },
        },
      ]
      const client = freshClient()
      client.setQueryData(sessionKeys.one('s1'), {
        pages: [journalPair()],
        pageParams: [undefined],
      })

      const { result } = renderHook(() => useLiveAsk(), { wrapper: wrapper(client) })
      await act(async () => {
        void result.current.ask({ query: 'кто назначает', session: 's1' })
      })
      await passOne()
      expect(result.current.live?.phase).toBe('done')

      // A finished preview is the record's stand-in, not a stuck one: the journal pair
      // renders through it, and the watchdog must not swap it out from under the reader.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60000)
      })
      expect(result.current.live?.phase).toBe('done')
    } finally {
      vi.useRealTimers()
    }
  })
})
