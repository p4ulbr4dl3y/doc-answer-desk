// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import { restoreSession } from './session'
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
