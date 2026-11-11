// @vitest-environment jsdom
import { renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useDocumentNav } from './useDocumentNav'

function cards(tops: number[]) {
  return tops.map((top, index) => {
    const card = document.createElement('div')
    card.dataset.pageIndex = String(index)
    card.getBoundingClientRect = () => ({ top }) as DOMRect
    card.scrollIntoView = vi.fn()
    document.body.append(card)
    return card
  })
}

function press(target: EventTarget, init: KeyboardEventInit) {
  target.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, ...init }))
}

function nav() {
  return renderHook(() =>
    useDocumentNav({
      documentId: 'doc-1',
      navigate: vi.fn() as never,
      pageFrom: undefined,
      pageTo: undefined,
      pageCount: 5,
      windowed: false,
      pagesError: false,
      pagesData: null,
      canGoBack: () => false,
      onBack: () => {},
    }),
  )
}

beforeEach(() => {
  document.body.innerHTML = ''
})

describe('useDocumentNav', () => {
  it('moves forward on the physical J key, so a Russian layout still works', () => {
    const pages = cards([0, 700, 1400])
    nav()

    press(document.body, { key: 'о', code: 'KeyJ' })

    expect(pages[1]?.scrollIntoView).toHaveBeenCalled()
  })

  it('leaves J and K to the focused control outside the reading area', () => {
    const pages = cards([0, 700, 1400])
    nav()
    const toolbar = document.createElement('button')
    document.body.append(toolbar)
    toolbar.focus()

    press(toolbar, { key: 'j', code: 'KeyJ' })

    // A letter that fires while the reader is on a button is a shortcut with no opt-out.
    expect(pages[1]?.scrollIntoView).not.toHaveBeenCalled()
  })

  it('keeps the arrows available to the whole screen', () => {
    const pages = cards([0, 700, 1400])
    nav()
    const toolbar = document.createElement('button')
    document.body.append(toolbar)
    toolbar.focus()

    press(toolbar, { key: 'ArrowRight', code: 'ArrowRight' })

    expect(pages[1]?.scrollIntoView).toHaveBeenCalled()
  })

  it('preserves the view mode in the URL when moving or resetting the page window', () => {
    const navigate = vi.fn()
    const { result } = renderHook(() =>
      useDocumentNav({
        documentId: 'doc-1',
        navigate: navigate as never,
        pageFrom: 1,
        pageTo: 2,
        pageCount: 5,
        windowed: true,
        pagesError: false,
        pagesData: null,
        canGoBack: () => false,
        onBack: () => {},
      }),
    )

    result.current.shift(1)
    const shiftCall = navigate.mock.calls[0]?.[0] as {
      search: (prev: { page_from?: number; page_to?: number; view?: 'scan' | 'split' }) => unknown
    }
    expect(shiftCall.search({ page_from: 1, page_to: 2, view: 'scan' })).toEqual({
      page_from: 2,
      page_to: 3,
      view: 'scan',
    })

    result.current.open({})
    const resetCall = navigate.mock.calls[1]?.[0] as {
      search: (prev: { page_from?: number; page_to?: number; view?: 'scan' | 'split' }) => unknown
    }
    expect(resetCall.search({ page_from: 2, page_to: 3, view: 'split' })).toEqual({
      view: 'split',
    })
  })
})
