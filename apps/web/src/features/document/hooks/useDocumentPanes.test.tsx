// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import type { KeyboardEvent, PointerEvent } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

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

  describe('the divider between side-by-side panes', () => {
    beforeEach(() => {
      window.localStorage.clear()
    })

    function mount() {
      const hook = renderHook(() => useDocumentPanes('doc-1', [], true, 'split', vi.fn() as never))
      const pane = (width: number) =>
        Object.defineProperty(document.createElement('div'), 'clientWidth', { value: width })
      hook.result.current.textPaneRef.current = pane(500)
      hook.result.current.scanPaneRef.current = pane(500)
      return hook
    }

    function pointer(clientX: number) {
      return {
        clientX,
        clientY: 0,
        button: 0,
        pointerId: 1,
        pointerType: 'mouse',
        preventDefault: vi.fn(),
        currentTarget: {
          setPointerCapture: vi.fn(),
          hasPointerCapture: () => true,
          releasePointerCapture: vi.fn(),
        },
      } as unknown as PointerEvent<HTMLDivElement>
    }

    function key(name: string) {
      return {
        key: name,
        shiftKey: false,
        preventDefault: vi.fn(),
      } as unknown as KeyboardEvent<HTMLDivElement>
    }

    it('starts even and follows the drag across the shared width', () => {
      const { result } = mount()
      expect(result.current.columnRatio).toBe(0.5)

      act(() => result.current.columnDivider.start(pointer(500)))
      act(() => result.current.columnDivider.move(pointer(650)))
      expect(result.current.columnRatio).toBeCloseTo(0.65)
      act(() => result.current.columnDivider.end(pointer(650)))
      expect(result.current.columnRatio).toBeCloseTo(0.65)
    })

    it('stops at the limits and snaps to the middle on release', () => {
      const { result } = mount()

      act(() => result.current.columnDivider.start(pointer(500)))
      act(() => result.current.columnDivider.move(pointer(0)))
      expect(result.current.columnRatio).toBe(result.current.MIN_SPLIT)
      act(() => result.current.columnDivider.end(pointer(0)))

      act(() => result.current.columnDivider.start(pointer(300)))
      act(() => result.current.columnDivider.move(pointer(520)))
      act(() => result.current.columnDivider.end(pointer(520)))
      expect(result.current.columnRatio).toBe(0.5)
    })

    it('moves with the arrows and resets to even', () => {
      const { result } = mount()

      act(() => result.current.columnDivider.key(key('ArrowRight')))
      expect(result.current.columnRatio).toBeCloseTo(0.55)
      act(() => result.current.columnDivider.key(key('ArrowLeft')))
      act(() => result.current.columnDivider.key(key('ArrowLeft')))
      expect(result.current.columnRatio).toBeCloseTo(0.45)
      act(() => result.current.columnDivider.reset())
      expect(result.current.columnRatio).toBe(0.5)
    })

    it('remembers the width apart from the stacked height', () => {
      const first = mount()
      act(() => first.result.current.columnDivider.key(key('ArrowRight')))
      expect(first.result.current.splitRatio).toBe(0.6)
      first.unmount()

      expect(window.localStorage.getItem('ocrrag.split.columns')).toBe('0.55')
      expect(mount().result.current.columnRatio).toBeCloseTo(0.55)
    })
  })
})
