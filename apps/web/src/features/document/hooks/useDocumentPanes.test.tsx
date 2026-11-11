// @vitest-environment jsdom
import { renderHook } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { KEEP_PLACE } from '@/lib/nav'

import { useDocumentPanes } from './useDocumentPanes'

describe('useDocumentPanes', () => {
  it('stays in text mode until a scan is confirmed available', () => {
    const navigate = vi.fn()
    const { result, rerender } = renderHook(
      ({ scanAvailable, view }: { scanAvailable: boolean; view?: 'scan' | 'split' }) =>
        useDocumentPanes('doc-1', [], scanAvailable, view, navigate as never),
      { initialProps: { scanAvailable: false, view: 'scan' as const } },
    )

    expect(result.current.viewMode).toBe('text')
    expect(result.current.comparing).toBe(false)

    rerender({ scanAvailable: true, view: 'scan' })
    expect(result.current.viewMode).toBe('scan')
    expect(result.current.comparing).toBe(false)
  })

  it('writes scan and split modes to the URL with KEEP_PLACE and omits default text', () => {
    const navigate = vi.fn()
    const { result, rerender } = renderHook(
      ({ view }: { view?: 'scan' | 'split' }) =>
        useDocumentPanes('doc-1', [], true, view, navigate as never),
      { initialProps: { view: undefined as 'scan' | 'split' | undefined } },
    )

    result.current.setViewMode('scan')
    expect(navigate).toHaveBeenCalledTimes(1)
    const toScan = navigate.mock.calls[0]?.[0] as {
      to: string
      params: { documentId: string }
      replace: boolean
      resetScroll: boolean
      search: (prev: Record<string, unknown>) => Record<string, unknown>
    }
    expect(toScan).toMatchObject({
      to: '/corpus/$documentId',
      params: { documentId: 'doc-1' },
      ...KEEP_PLACE,
    })
    expect(toScan.search({ page_from: 0, page_to: 1 })).toEqual({
      page_from: 0,
      page_to: 1,
      view: 'scan',
    })

    rerender({ view: 'scan' })
    result.current.setViewMode('text')
    const toText = navigate.mock.calls[1]?.[0] as {
      search: (prev: Record<string, unknown>) => Record<string, unknown>
    }
    expect(toText.search({ page_from: 0, page_to: 1, view: 'scan' })).toEqual({
      page_from: 0,
      page_to: 1,
      view: undefined,
    })
  })
})
