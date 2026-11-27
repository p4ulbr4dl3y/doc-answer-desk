// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { LiveTurn } from '@/api/queries'
import type { SessionMessage } from '@/api/types'

import { endSession, restoreSession, withoutLivePair } from './session'
import { getToken, setToken } from './token'

afterEach(() => {
  vi.restoreAllMocks()
  setToken(null)
  document.cookie = 'ocrrag.csrf=; Path=/; Max-Age=0'
})

describe('browser session recovery', () => {
  it('restores the bearer only by POSTing refresh when the CSRF cookie exists', async () => {
    document.cookie = 'ocrrag.csrf=csrf-test; Path=/'
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input)
      if (url.endsWith('/csrf')) {
        return new Response(JSON.stringify({ csrf_token: 'csrf-test' }), { status: 200 })
      }
      expect(url.endsWith('/refresh')).toBe(true)
      expect(init?.method).toBe('POST')
      return new Response(JSON.stringify({ access_token: 'refreshed-secret' }), { status: 200 })
    })

    await restoreSession()

    expect(getToken()).toBe('refreshed-secret')
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(JSON.stringify(fetchMock.mock.calls)).not.toContain('localStorage')
  })

  it('does not try to refresh an installation without a session cookie', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
    await restoreSession()
    expect(fetchMock).not.toHaveBeenCalled()
  })
})

describe('ending the browser session', () => {
  it('asks the server to expire the cookie the page cannot reach', async () => {
    document.cookie = 'ocrrag.csrf=csrf-test; Path=/'
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response(null, { status: 204 }))

    expect(await endSession()).toBe(true)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]!
    expect(String(url)).toBe('/v1/auth/logout')
    expect(init?.method).toBe('POST')
    expect(init?.credentials).toBe('same-origin')
    expect(document.cookie).not.toContain('ocrrag.csrf=')
  })

  // The bug this closes: sign-out forgot the key, the reload found the cookie and signed the
  // reader back in. Even when the server cannot be reached, this tab must not do that.
  it('does not restore the session after a sign-out the server never heard', async () => {
    document.cookie = 'ocrrag.csrf=csrf-test; Path=/'
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('offline'))

    expect(await endSession()).toBe(false)
    fetchMock.mockClear()
    await restoreSession()

    expect(fetchMock).not.toHaveBeenCalled()
    expect(getToken()).toBeNull()
  })
})

describe('live turn identity', () => {
  it('hides the identified pair despite normalized whitespace and intervening turns', () => {
    const messages = [
      { seq: 1, role: 'user', text: 'Один вопрос' },
      { seq: 4, role: 'assistant', text: 'Первый ответ' },
      { seq: 5, role: 'user', text: 'Один вопрос' },
      { seq: 8, role: 'assistant', text: 'Второй ответ' },
    ] as SessionMessage[]
    const live = {
      phase: 'done',
      query: '  Один   вопрос ',
      messageSeq: 8,
      questionSeq: 5,
    } as LiveTurn
    expect(withoutLivePair(messages, live)).toEqual(messages.slice(0, 2))
    expect(withoutLivePair(messages.slice(0, 2), live)).toEqual(messages.slice(0, 2))
    // Concurrent writes need not put the matching question immediately before the answer.
    const interleaved = [messages[0]!, messages[2]!, messages[1]!, messages[3]!]
    expect(withoutLivePair(interleaved, live)).toEqual([messages[0], messages[1]])
  })

  it('uses the old tail text rule only when no identity is available', () => {
    const messages = [
      { seq: 1, role: 'user', text: 'Вопрос' },
      { seq: 2, role: 'assistant', text: 'Ответ' },
    ] as SessionMessage[]
    const live = { phase: 'done', query: 'Вопрос', messageSeq: 0, questionSeq: 0 } as LiveTurn
    expect(withoutLivePair(messages, live)).toEqual([])
    expect(withoutLivePair(messages, { ...live, query: 'Другой' })).toEqual(messages)
    // Whitespace the wire may carry does not make it a different question.
    expect(withoutLivePair(messages, { ...live, query: '  Вопрос ' })).toEqual([])
  })

  it('hides the journal copy of a streaming question, once', () => {
    // The journal is written before the answer, so a refetch mid-stream already
    // carries the question the live turn shows: without the hide it prints twice.
    const messages = [
      { seq: 1, role: 'user', text: 'сколько стоит килограмм сыра' },
    ] as SessionMessage[]
    const live = {
      phase: 'streaming',
      query: 'сколько стоит килограмм сыра',
      messageSeq: 0,
      questionSeq: 0,
    } as LiveTurn
    expect(withoutLivePair(messages, live)).toEqual([])
    // Whitespace the wire may carry does not make it a different question.
    expect(
      withoutLivePair(messages, { ...live, query: '  сколько   стоит  килограмм сыра ' }),
    ).toEqual([])
    expect(withoutLivePair(messages, { ...live, query: 'другой вопрос' })).toEqual(messages)
  })

  it('keeps an answered identical question while hiding the streaming one', () => {
    const messages = [
      { seq: 1, role: 'user', text: 'сколько стоит килограмм сыра' },
      { seq: 2, role: 'assistant', text: 'Дорого.' },
      { seq: 3, role: 'user', text: 'сколько стоит килограмм сыра' },
    ] as SessionMessage[]
    const live = {
      phase: 'streaming',
      query: 'сколько стоит килограмм сыра',
      messageSeq: 0,
      questionSeq: 0,
    } as LiveTurn
    expect(withoutLivePair(messages, live)).toEqual(messages.slice(0, 2))
    // A refetch that landed before the journal write must not hide the finished turn.
    expect(withoutLivePair(messages.slice(0, 2), live)).toEqual(messages.slice(0, 2))
  })
})
