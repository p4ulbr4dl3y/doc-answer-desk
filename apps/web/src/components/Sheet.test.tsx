// @vitest-environment jsdom
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { act } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { Sheet } from './Sheet'

/**
 * jsdom has no media queries, and this surface's whole point is that it is two surfaces:
 * a column in the margin and a dialog over the page. The stub decides which one the test
 * is standing in front of.
 */
function viewport(wide: boolean) {
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches: query.includes('64rem') ? wide : false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  )
}

beforeEach(() => {
  document.body.style.overflow = ''
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('Sheet', () => {
  it('is a labelled column beside the page while there is a margin for one', () => {
    viewport(true)
    document.body.style.overflow = ''
    render(
      <Sheet label="Проверка источников" onDismiss={() => {}}>
        <p>источник</p>
      </Sheet>,
    )

    expect(screen.getByRole('complementary', { name: 'Проверка источников' })).toBeInTheDocument()
    // The page behind a margin panel is still the page: nothing is locked.
    expect(document.body.style.overflow).toBe('')
  })

  it('is a dialog over the page when there is no margin, and locks the page behind it', async () => {
    viewport(false)
    const { unmount } = render(
      <Sheet label="Вопросы диалога" onDismiss={() => {}}>
        <p>вопрос</p>
      </Sheet>,
    )

    const dialog = await screen.findByRole('dialog', { name: 'Вопросы диалога' })
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    // Modal sheets portal to document.body so parent stacking contexts cannot trap them
    // underneath the mobile tab bar.
    expect(dialog.parentElement).toBe(document.body)
    // A sheet that covers the page while the page scrolls under the thumb is not attached
    // to anything.
    await waitFor(() => expect(document.body.style.overflow).toBe('hidden'))
    unmount()
    expect(document.body.style.overflow).toBe('')
  })

  it('takes the focus on the way in and gives it back to the control that opened it', async () => {
    viewport(true)
    const opener = document.createElement('button')
    opener.textContent = 'открыть'
    document.body.append(opener)
    opener.focus()

    const { unmount } = render(
      <Sheet label="Проверка источников" onDismiss={() => {}}>
        <p>источник</p>
      </Sheet>,
    )
    const panel = screen.getByRole('complementary', { name: 'Проверка источников' })
    await waitFor(() => expect(panel).toHaveFocus())

    unmount()
    expect(opener).toHaveFocus()
    opener.remove()
  })

  it('closes on Escape and keeps Tab inside while it covers the page', async () => {
    viewport(false)
    const onDismiss = vi.fn()
    render(
      <Sheet label="Вопросы диалога" onDismiss={onDismiss}>
        <button type="button">первый</button>
        <button type="button">последний</button>
      </Sheet>,
    )

    const last = await screen.findByRole('button', { name: 'последний' })
    last.focus()
    await userEvent.tab()
    // Tab out of the last control of a dialog lands on its first, not on the page behind.
    expect(screen.getByRole('button', { name: 'первый' })).toHaveFocus()

    await userEvent.keyboard('{Escape}')
    expect(onDismiss).toHaveBeenCalled()
  })

  it('dismisses when the sheet is dragged down past the threshold', async () => {
    viewport(false)
    const onDismiss = vi.fn()
    render(
      <Sheet label="Вопросы диалога" onDismiss={onDismiss}>
        <p>вопрос</p>
      </Sheet>,
    )
    const handle = (await screen.findByRole('dialog')).firstElementChild as HTMLElement

    act(() => {
      handle.dispatchEvent(
        new PointerEvent('pointerdown', { pointerType: 'touch', clientY: 100, bubbles: true }),
      )
      handle.dispatchEvent(
        new PointerEvent('pointerup', { pointerType: 'touch', clientY: 300, bubbles: true }),
      )
    })
    expect(onDismiss).toHaveBeenCalled()
  })

  it('ignores a mouse, which does not drag a bottom sheet', async () => {
    viewport(false)
    const onDismiss = vi.fn()
    render(
      <Sheet label="Вопросы диалога" onDismiss={onDismiss}>
        <p>вопрос</p>
      </Sheet>,
    )
    const handle = (await screen.findByRole('dialog')).firstElementChild as HTMLElement

    act(() => {
      handle.dispatchEvent(
        new PointerEvent('pointerdown', { pointerType: 'mouse', clientY: 100, bubbles: true }),
      )
      handle.dispatchEvent(
        new PointerEvent('pointerup', { pointerType: 'mouse', clientY: 300, bubbles: true }),
      )
    })
    expect(onDismiss).not.toHaveBeenCalled()
  })
})
