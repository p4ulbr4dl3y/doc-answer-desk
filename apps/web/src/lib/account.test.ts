// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest'

import type { MeResponse } from '@/api/types'
import { canSignOut, clearSession, describeKey, scopeLabels } from '@/lib/account'
import { SCAN_TONE_KEY, THEME_KEY } from '@/lib/theme'
import { getToken, setToken } from '@/lib/token'

const token = { kind: 'token', scopes: ['ask', 'search', 'ingest'] } as MeResponse
const local = { kind: 'local', scopes: [] } as MeResponse

describe('describeKey', () => {
  it('names the work a key can do, in the order a reader reaches for it', () => {
    expect(describeKey(token)).toBe('Ключ доступа: вопросы, поиск, загрузка и правка')
  })

  it('prints a scope it does not know instead of hiding it', () => {
    expect(scopeLabels(['purge', 'search'])).toEqual(['поиск', 'purge'])
  })

  it('does not pretend a key without scopes is broken', () => {
    expect(describeKey({ kind: 'token', scopes: [] } as MeResponse)).toBe('Ключ доступа без прав')
  })

  it('says when there is no key at all', () => {
    expect(describeKey(local)).toBe('Локальный доступ без ключа')
    expect(describeKey(undefined)).toBe('Проверяю ключ…')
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
