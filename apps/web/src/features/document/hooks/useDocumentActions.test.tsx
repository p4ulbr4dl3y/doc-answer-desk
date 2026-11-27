// @vitest-environment jsdom
import { renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useDocumentActions } from './useDocumentActions'

const mocks = vi.hoisted(() => ({
  original: vi.fn(),
  saveAs: vi.fn(),
  remove: vi.fn(),
  rename: vi.fn(),
  reread: vi.fn(),
  pending: false,
  error: null as unknown,
}))

vi.mock('@/api/queries', () => ({
  useDocumentOriginal: () => ({
    mutateAsync: mocks.original,
    isPending: mocks.pending,
    error: mocks.error,
  }),
  useDeleteDocument: () => ({ mutateAsync: mocks.remove, isPending: false, error: null }),
  useUpdateDocumentMeta: () => ({ mutateAsync: mocks.rename, isPending: false, error: null }),
  useRereadDocument: () => ({ mutateAsync: mocks.reread, isPending: false, error: null }),
  useThoroughReading: () => false,
}))

vi.mock('@/lib/download', () => ({ saveAs: mocks.saveAs }))

function actions(fileName = 'договор.pdf') {
  return renderHook(() =>
    useDocumentActions({
      documentId: 'doc-1',
      title: 'Договор поставки',
      fileName,
      onDeleted: vi.fn(),
    }),
  )
}

describe('useDocumentActions, the file itself', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.pending = false
    mocks.error = null
    mocks.original.mockResolvedValue(new Blob(['%PDF-1.7']))
  })

  it('hands the bytes over under the name the file arrived with', async () => {
    // The title is a human label; the file a colleague opens should still be the file.
    const { result } = actions()

    await result.current.downloadOriginal()

    expect(mocks.saveAs).toHaveBeenCalledTimes(1)
    const [blob, name] = mocks.saveAs.mock.calls[0] ?? []
    expect(blob).toBeInstanceOf(Blob)
    expect(name).toBe('договор.pdf')
  })

  it('falls back to the title when the document has no stored file name', async () => {
    const { result } = actions('')

    await result.current.downloadOriginal()

    expect(mocks.saveAs.mock.calls[0]?.[1]).toBe('Договор поставки')
  })

  it('saves nothing when the server refused, and keeps the refusal to show', async () => {
    const refusal = new Error('415')
    mocks.original.mockRejectedValueOnce(refusal)
    mocks.error = refusal
    const { result } = actions()

    await result.current.downloadOriginal()

    expect(mocks.saveAs).not.toHaveBeenCalled()
    await waitFor(() => expect(result.current.downloadError).toBe(refusal))
  })
})
