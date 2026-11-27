// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { MeResponse } from '@/api/types'
import { canManageAccess, canSignOut, clearSession, describeKey, signOut } from '@/lib/account'
import { SCAN_TONE_KEY, THEME_KEY } from '@/lib/theme'
import { getToken, setToken } from '@/lib/token'

const token = { kind: 'token', scopes: ['ask', 'search', 'ingest'] } as MeResponse
const local = { kind: 'local', scopes: [] } as MeResponse

describe('describeKey', () => {
  // Silent by default. The scopes were the loudest thing in the menu and the only reader who
  // needs them reads API docs; a heading over a button the reader pressed says nothing.
  it('says nothing about a key that works', () => {
    expect(describeKey(token)).toBeNull()
    expect(describeKey(undefined)).toBeNull()
  })

  it('explains the states the menu cannot show on its own', () => {
    expect(describeKey(local)).toBe('Локальный доступ без ключа')
    expect(describeKey({ kind: 'token', scopes: [] } as MeResponse)).toBe('Ключ доступа без прав')
  })

  // A name is identity: with several keys in circulation, "which one am I" is a question
  // the reader cannot answer from the screen. A deployment-file token has no name, and one
  // is not invented for it.
  it('names the key the browser is holding, and only then', () => {
    expect(describeKey({ kind: 'token', scopes: ['ask'], name: 'Анна П.' } as MeResponse)).toBe(
      'Ключ «Анна П.»',
    )
    expect(describeKey({ kind: 'token', scopes: ['ask'] } as MeResponse)).toBeNull()
  })
})

describe('canManageAccess', () => {
  it('is the local process or a key with the admin scope', () => {
    expect(canManageAccess(local)).toBe(true)
    expect(canManageAccess({ kind: 'token', scopes: ['*'] } as MeResponse)).toBe(true)
    expect(canManageAccess({ kind: 'token', scopes: ['ask', 'keys:admin'] } as MeResponse)).toBe(
      true,
    )
    expect(canManageAccess({ kind: 'token', scopes: ['ask'] } as MeResponse)).toBe(false)
    expect(canManageAccess(undefined)).toBe(false)
  })
})

describe('signing out', () => {
  beforeEach(() => {
    setToken(null)
  })

  it('is offered only when there is a key to give up', () => {
    expect(canSignOut(token)).toBe(true)
    expect(canSignOut(local)).toBe(false)
    expect(canSignOut(undefined)).toBe(false)
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  // Order matters: the key is gone before the request, the reload comes after the server
  // has expired the cookie — reloading first would trade the cookie for the key again.
  it('forgets the key, ends the server session, and only then reloads', async () => {
    setToken('secret-key')
    const order: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      order.push(`${String(input)} key=${getToken() ?? 'none'}`)
      return new Response(null, { status: 204 })
    })
    vi.stubGlobal('location', { replace: (to: string) => order.push(`reload ${to}`) })

    await signOut()

    expect(order).toEqual(['/v1/auth/logout key=none', 'reload /'])
  })

  it('drops the key and leaves the room as it was', () => {
    setToken('secret-key')
    window.localStorage.setItem(THEME_KEY, 'dark')
    window.localStorage.setItem(SCAN_TONE_KEY, 'lamp')

    clearSession()

    expect(getToken()).toBeNull()
    expect(window.localStorage.getItem('ocrrag.token')).toBeNull()
    // The room is a device preference, not session data.
    expect(window.localStorage.getItem(THEME_KEY)).toBe('dark')
    expect(window.localStorage.getItem(SCAN_TONE_KEY)).toBe('lamp')
  })
})
