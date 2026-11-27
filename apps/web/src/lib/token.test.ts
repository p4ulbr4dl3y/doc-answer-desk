// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'

describe('in-memory bearer token', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.resetModules()
  })

  it('never reads or writes a bearer to web storage', async () => {
    localStorage.setItem('ocrrag.token', 'legacy-secret')
    const token = await import('./token')
    expect(token.getToken()).toBeNull()
    expect(localStorage.getItem('ocrrag.token')).toBeNull()
    token.setToken('memory-secret')
    expect(token.getToken()).toBe('memory-secret')
    expect(localStorage.getItem('ocrrag.token')).toBeNull()
  })
})
