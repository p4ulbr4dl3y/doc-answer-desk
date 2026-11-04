// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { copyText } from '@/lib/clipboard'
import { useCopy } from './useCopy'

vi.mock('@/lib/clipboard', () => ({ copyText: vi.fn() }))

const copyMock = vi.mocked(copyText)

describe('useCopy', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    copyMock.mockReset()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('shows the tick, then forgets it on a clock of its own', async () => {
    copyMock.mockResolvedValue(true)
    const { result } = renderHook(() => useCopy())
    expect(result.current.state).toBe('idle')

    await act(async () => {
      await result.current.copy('текст')
    })
    expect(result.current.state).toBe('copied')
    expect(copyMock).toHaveBeenCalledWith('текст')

    act(() => vi.advanceTimersByTime(1600))
    expect(result.current.state).toBe('idle')
  })

  it('keeps a refusal longer than a tick: it has to be read', async () => {
    copyMock.mockResolvedValue(false)
    const { result } = renderHook(() => useCopy())

    await act(async () => {
      await result.current.copy('текст')
    })
    expect(result.current.state).toBe('failed')

    act(() => vi.advanceTimersByTime(2000))
    expect(result.current.state).toBe('failed')
    act(() => vi.advanceTimersByTime(1200))
    expect(result.current.state).toBe('idle')
  })

  it('a second copy cancels the first clock instead of racing it', async () => {
    copyMock.mockResolvedValue(true)
    const { result } = renderHook(() => useCopy())

    await act(async () => {
      await result.current.copy('раз')
    })
    act(() => vi.advanceTimersByTime(1500))
    await act(async () => {
      await result.current.copy('два')
    })
    // The first timer would have fired here and cleared the second tick.
    act(() => vi.advanceTimersByTime(500))
    expect(result.current.state).toBe('copied')
  })
})
