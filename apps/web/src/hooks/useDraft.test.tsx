// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'

import { useDraft } from './useDraft'

beforeEach(() => {
  window.sessionStorage.clear()
})

describe('useDraft', () => {
  it('persists an unsent draft across reloads and isolates keys', () => {
    const first = renderHook(({ key }) => useDraft(key), {
      initialProps: { key: 'session:s1' },
    })

    act(() => first.result.current[1]('черновик первого диалога'))
    expect(first.result.current[0]).toBe('черновик первого диалога')

    // Switching dialogues switches drafts immediately on render without leaking.
    first.rerender({ key: 'session:s2' })
    expect(first.result.current[0]).toBe('')
    act(() => first.result.current[1]('вопрос во втором'))

    first.unmount()

    // Simulate reload of the first dialogue.
    const reloaded = renderHook(() => useDraft('session:s1'))
    expect(reloaded.result.current[0]).toBe('черновик первого диалога')

    // Clearing removes it from sessionStorage.
    act(() => reloaded.result.current[1](''))
    reloaded.unmount()
    const afterClear = renderHook(() => useDraft('session:s1'))
    expect(afterClear.result.current[0]).toBe('')
  })

  it('prefers a URL seed when arriving from search while still allowing clearing', () => {
    window.sessionStorage.clear()
    const { result } = renderHook(() => useDraft('new', 'сроки оплаты'))
    expect(result.current[0]).toBe('сроки оплаты')

    act(() => result.current[1](''))
    expect(result.current[0]).toBe('')
  })
})
