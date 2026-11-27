// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { useDocumentPanels } from './useDocumentPanels'

afterEach(() => {
  document.body.replaceChildren()
})

function trigger(): HTMLButtonElement {
  const button = document.createElement('button')
  document.body.append(button)
  return button
}

describe('the document panels', () => {
  it('closes the outline on Escape and gives focus back to its trigger', () => {
    const button = trigger()
    const { result } = renderHook(() => useDocumentPanels())
    result.current.outlineButtonRef.current = button

    act(() => result.current.setOutlineOpen(true))
    expect(result.current.outlineOpen).toBe(true)

    act(() => {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    })
    expect(result.current.outlineOpen).toBe(false)
    expect(button).toHaveFocus()
  })

  it('closes the page jump on Escape and gives focus back to its own trigger', () => {
    const pages = trigger()
    const outline = trigger()
    const { result } = renderHook(() => useDocumentPanels())
    result.current.pagesButtonRef.current = pages
    result.current.outlineButtonRef.current = outline

    act(() => result.current.setPagesOpen(true))
    act(() => {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    })
    expect(result.current.pagesOpen).toBe(false)
    expect(pages).toHaveFocus()
    expect(outline).not.toHaveFocus()
  })
})
