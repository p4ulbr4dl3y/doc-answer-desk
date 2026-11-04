// @vitest-environment jsdom
import { renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useBlobUrl } from './useBlobUrl'

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.runOnlyPendingTimers()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('useBlobUrl', () => {
  it('creates a URL for the bytes and revokes it when they are gone', () => {
    const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:page-1')
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    const blob = new Blob(['scan'])

    const { result, rerender, unmount } = renderHook(({ value }) => useBlobUrl(value), {
      initialProps: { value: blob as Blob | undefined },
    })

    expect(result.current).toBe('blob:page-1')
    expect(create).toHaveBeenCalledWith(blob)

    rerender({ value: undefined })
    vi.runAllTimers()
    expect(revoke).toHaveBeenCalledWith('blob:page-1')
    expect(result.current).toBeUndefined()

    unmount()
  })

  it('revokes the previous URL when another page arrives', () => {
    vi.spyOn(URL, 'createObjectURL')
      .mockReturnValueOnce('blob:first')
      .mockReturnValueOnce('blob:second')
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})

    const { rerender } = renderHook(({ value }) => useBlobUrl(value), {
      initialProps: { value: new Blob(['one']) as Blob | undefined },
    })
    rerender({ value: new Blob(['two']) })
    vi.runAllTimers()

    expect(revoke).toHaveBeenCalledWith('blob:first')
  })

  it('keeps a URL that a remount asks for again, so the image never breaks', () => {
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:remount')
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})

    const first = renderHook(() => useBlobUrl(new Blob(['scan'])))
    first.unmount()
    // A new instance mounts before the deferred revoke has run.
    const second = renderHook(() => useBlobUrl(new Blob(['scan'])))
    vi.runAllTimers()

    expect(second.result.current).toBe('blob:remount')
    expect(revoke).not.toHaveBeenCalled()
  })
})
