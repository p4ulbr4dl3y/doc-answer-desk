// @vitest-environment jsdom
import { renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useBlobUrl } from './blobUrl'

afterEach(() => {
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

    expect(revoke).toHaveBeenCalledWith('blob:first')
  })
})
