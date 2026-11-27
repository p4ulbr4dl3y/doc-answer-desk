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

  it('a new subject forgets the old tick and its clock', async () => {
    copyMock.mockResolvedValue(true)
    const { result, rerender } = renderHook(({ subject }) => useCopy(subject), {
      initialProps: { subject: 'первая ячейка' },
    })

    await act(async () => {
      await result.current.copy('раз')
    })
    expect(result.current.state).toBe('copied')

    rerender({ subject: 'вторая ячейка' })
    expect(result.current.state).toBe('idle')
    act(() => vi.advanceTimersByTime(1600))
    expect(result.current.state).toBe('idle')

    await act(async () => {
      await result.current.copy('два')
    })
    expect(result.current.state).toBe('copied')
  })

  it('a copy that finishes after the subject changed does not mark the new one', async () => {
    let finish: (done: boolean) => void = () => {}
    copyMock.mockImplementation(
      () =>
        new Promise<boolean>((resolve) => {
          finish = resolve
        }),
    )
    const { result, rerender } = renderHook(({ subject }) => useCopy(subject), {
      initialProps: { subject: 'первая ячейка' },
    })

    let pending: Promise<void> = Promise.resolve()
    act(() => {
      pending = result.current.copy('раз')
    })
    rerender({ subject: 'вторая ячейка' })
    await act(async () => {
      finish(true)
      await pending
    })

    expect(result.current.state).toBe('idle')
  })
})
