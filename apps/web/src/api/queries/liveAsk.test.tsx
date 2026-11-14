// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { sessionKeys } from '@/api/keys'
import type { AskStreamEvent } from '@/api/stream'
import { useLiveAsk } from '@/api/queries/sessions'

/** The stream is driven by the test, one event at a time: the states between the frames
 * are the point, and a generator that runs to the end never shows them. */
const stream = vi.hoisted(() => ({ events: [] as unknown[], gate: null as null | (() => void) }))

vi.mock('@/api/stream', () => ({
  askStream: async function* () {
    for (const event of stream.events) {
      // Hand the test a way to let exactly this event through; the next one waits its turn.
      await new Promise<void>((resolve) => {
        stream.gate = resolve
      })
      yield event as AskStreamEvent
    }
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
    })

    // The question must not vanish under the reader's hands: the server closes the turn
    // in the journal, and this frozen preview stands in until that record is read back.
    expect(result.current.live?.phase).toBe('stopped')
    expect(result.current.live?.query).toBe('сроки оплаты')
    expect(invalidate).toHaveBeenCalledWith({ queryKey: sessionKeys.one('s1') })
  })
})
