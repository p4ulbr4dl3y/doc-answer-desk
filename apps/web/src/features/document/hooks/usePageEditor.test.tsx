// @vitest-environment jsdom
import { renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { PageLayoutBody } from '@/api/types'

import { usePageEditor } from './usePageEditor'

const mocks = vi.hoisted(() => ({
  putLayout: vi.fn(),
  restoreLayout: vi.fn(),
  reindex: vi.fn(),
  refetchReview: vi.fn(),
}))

vi.mock('@tanstack/react-router', () => ({
  useBlocker: () => ({ status: 'unblocked' }),
}))

vi.mock('@/api/queries', () => ({
  usePutPageLayout: () => ({ mutateAsync: mocks.putLayout, isPending: false }),
  useDeletePageLayout: () => ({ mutateAsync: mocks.restoreLayout, isPending: false }),
  useReindexDocument: () => ({
    mutateAsync: mocks.reindex,
    mutate: vi.fn(),
    isPending: false,
    data: { chunks: 24 },
    error: null,
  }),
  useRecognizeRegion: () => ({
    mutate: vi.fn(),
    reset: vi.fn(),
    isPending: false,
    data: undefined,
    error: null,
  }),
  useRereadPage: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useThoroughReading: () => false,
}))

const body: PageLayoutBody = {
  expected_revision: 0,
  page: { index: 0, width: 100, height: 100, blocks: [] },
}

function editor() {
  return renderHook(() =>
    usePageEditor({
      documentId: 'doc-1',
      correctionsByPage: new Map([[0, { revision: 3 }]]),
      refetchReview: mocks.refetchReview,
    }),
  )
}

describe('usePageEditor, a correction reaches search', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.putLayout.mockResolvedValue({ revision: 4, reindex_required: true })
    mocks.restoreLayout.mockResolvedValue({ revision: 0, reindex_required: true })
    mocks.reindex.mockResolvedValue({ chunks: 24 })
  })

  it('rebuilds the chunks after a save that asks for it', async () => {
    const { result } = editor()

    await expect(result.current.savePage(0, body)).resolves.toEqual({ saved: true, revision: 4 })

    expect(mocks.putLayout).toHaveBeenCalledWith({ index: 0, body })
    expect(mocks.reindex).toHaveBeenCalledTimes(1)
  })

  it('does not rebuild when the server says the page did not move the chunks', async () => {
    mocks.putLayout.mockResolvedValue({ revision: 4, reindex_required: false })
    const { result } = editor()

    await result.current.savePage(0, body)

    expect(mocks.reindex).not.toHaveBeenCalled()
  })

  it('keeps the page saved when the rebuild refuses', async () => {
    mocks.reindex.mockRejectedValue(new Error('offline'))
    const { result } = editor()

    await expect(result.current.savePage(0, body)).resolves.toEqual({ saved: true, revision: 4 })

    expect(mocks.reindex).toHaveBeenCalledTimes(1)
  })

  it('rebuilds after returning the page to the machine reading', async () => {
    const { result } = editor()

    const restore = result.current.restorePage(0)
    expect(restore).toBeTypeOf('function')
    await restore!()

    expect(mocks.restoreLayout).toHaveBeenCalledWith({ index: 0, expectedRevision: 3 })
    expect(mocks.reindex).toHaveBeenCalledTimes(1)
  })

  it('has nothing to restore on a page the machine still owns', () => {
    const { result } = renderHook(() =>
      usePageEditor({
        documentId: 'doc-1',
        correctionsByPage: new Map([[0, { revision: 0 }]]),
        refetchReview: mocks.refetchReview,
      }),
    )

    expect(result.current.restorePage(0)).toBeUndefined()
    expect(mocks.restoreLayout).not.toHaveBeenCalled()
    expect(mocks.reindex).not.toHaveBeenCalled()
  })
})
