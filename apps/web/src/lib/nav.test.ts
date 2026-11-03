import { describe, expect, it } from 'vitest'

import { isReload, rememberPlace, takePlace } from './nav'

function fakeStore(): Storage {
  const map = new Map<string, string>()
  return {
    get length() {
      return map.size
    },
    clear: () => map.clear(),
    getItem: (key: string) => map.get(key) ?? null,
    key: (index: number) => [...map.keys()][index] ?? null,
    removeItem: (key: string) => void map.delete(key),
    setItem: (key: string, value: string) => void map.set(key, value),
  }
}

describe('the place a dialogue was left at', () => {
  it('gives it back to the reload of the same dialogue', () => {
    const store = fakeStore()
    rememberPlace(store, { sessionId: 's1', y: 3000 })

    expect(takePlace(store, 's1')).toBe(3000)
  })

  it('hands it out once, so a later visit opens at the latest turn', () => {
    const store = fakeStore()
    rememberPlace(store, { sessionId: 's1', y: 3000 })

    expect(takePlace(store, 's1')).toBe(3000)
    expect(takePlace(store, 's1')).toBeNull()
  })

  it('refuses a place left by another dialogue', () => {
    const store = fakeStore()
    rememberPlace(store, { sessionId: 's1', y: 3000 })

    expect(takePlace(store, 's2')).toBeNull()
    // The place of `s1` is spent either way: it was a reload, and it did not apply.
    expect(takePlace(store, 's1')).toBeNull()
  })

  it('survives a storage that cannot keep anything', () => {
    const store = fakeStore()
    store.setItem = () => {
      throw new Error('quota')
    }
    expect(() => rememberPlace(store, { sessionId: 's1', y: 3000 })).not.toThrow()
    expect(takePlace(store, 's1')).toBeNull()
  })

  it('treats a reload as the same reading and a navigation as a new one', () => {
    expect(isReload('reload')).toBe(true)
    expect(isReload('navigate')).toBe(false)
    expect(isReload(undefined)).toBe(false)
  })
})
