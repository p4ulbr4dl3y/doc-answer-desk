// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { LiveTurn } from '@/api/queries'
import type { SessionMessage } from '@/api/types'

import { restoreSession, withoutLivePair } from './session'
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
  })
})
