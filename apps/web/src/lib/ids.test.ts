import { describe, expect, it } from 'vitest'

import { isSessionId, newSessionId } from './ids'

describe('session ids', () => {
  it('accepts what the API accepts', () => {
    expect(isSessionId('a')).toBe(true)
    expect(isSessionId('0f8fad5b-d9cb-469f-a165-70867728950e')).toBe(true)
    expect(isSessionId('s_1-x')).toBe(true)
  })

  it('rejects what the API rejects', () => {
    expect(isSessionId('')).toBe(false)
    expect(isSessionId('-leading')).toBe(false)
    expect(isSessionId('has space')).toBe(false)
    expect(isSessionId('a'.repeat(129))).toBe(false)
  })

  it('mints two distinct valid ids', () => {
    const first = newSessionId()
    const second = newSessionId()
    expect(isSessionId(first)).toBe(true)
    expect(isSessionId(second)).toBe(true)
    expect(first).not.toBe(second)
  })
})
