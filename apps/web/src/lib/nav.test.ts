import { describe, expect, it } from 'vitest'

import {
  isReload,
  readDraft,
  rememberDocumentPlace,
  rememberPlace,
  returnsToPlace,
  takeDocumentPlace,
  takePlace,
  writeDraft,
} from './nav'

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

describe('the place a document was left at', () => {
  it('restores window and split-pane positions once for the reloaded document', () => {
    const store = fakeStore()
    rememberDocumentPlace(store, { documentId: 'doc-1', y: 1800 })
    expect(takeDocumentPlace(store, 'doc-1')).toEqual({ y: 1800, paneY: undefined })
    expect(takeDocumentPlace(store, 'doc-1')).toBeNull()

    rememberDocumentPlace(store, { documentId: 'doc-1', y: 0, paneY: 640 })
    expect(takeDocumentPlace(store, 'doc-1')).toEqual({ y: 0, paneY: 640 })
  })

  it('discards a place recorded for another document or at the very top', () => {
    const store = fakeStore()
    rememberDocumentPlace(store, { documentId: 'doc-1', y: 1200 })
    expect(takeDocumentPlace(store, 'doc-2')).toBeNull()

    rememberDocumentPlace(store, { documentId: 'doc-1', y: 0 })
    expect(takeDocumentPlace(store, 'doc-1')).toBeNull()
  })
})

describe('unsent composer drafts in sessionStorage', () => {
  it('keeps each session draft isolated, clears blank drafts and caps history', () => {
    const store = fakeStore()
    writeDraft(store, 'session:s1', 'сроки оплаты')
    writeDraft(store, 'session:s2', 'кто подписал акт')
    expect(readDraft(store, 'session:s1')).toBe('сроки оплаты')
    expect(readDraft(store, 'session:s2')).toBe('кто подписал акт')

    writeDraft(store, 'session:s1', '   ')
    expect(readDraft(store, 'session:s1')).toBe('')
    expect(readDraft(store, 'session:s2')).toBe('кто подписал акт')

    for (let i = 0; i < 25; i++) {
      writeDraft(store, `session:extra-${i}`, `вопрос ${i}`)
    }
    expect(readDraft(store, 'session:s2')).toBe('')
    expect(readDraft(store, 'session:extra-24')).toBe('вопрос 24')
  })
})

describe('coming back', () => {
  it('treats a reload and a browser Back as the same return', () => {
    expect(returnsToPlace('reload')).toBe(true)
    expect(returnsToPlace('back_forward')).toBe(true)
    expect(returnsToPlace('navigate')).toBe(false)
  })

  it('reads a Back and a Forward inside the tab from the entry the router wrote', () => {
    // A route change inside one tab reports `navigate` forever; the entry itself says
    // whether this document has stood on it before, and that is the return.
    const stub = (key: string) => {
      Object.defineProperty(globalThis, 'history', {
        value: { state: { key, __TSR_key: key } },
        configurable: true,
        writable: true,
      })
    }
    stub('a') // the page the reader loaded
    expect(returnsToPlace('navigate')).toBe(false)
    stub('b') // a citation pushed a document
    expect(returnsToPlace('navigate')).toBe(false)
    stub('a') // Back
    expect(returnsToPlace('navigate')).toBe(true)
    stub('b') // Forward
    expect(returnsToPlace('navigate')).toBe(true)
  })
})
