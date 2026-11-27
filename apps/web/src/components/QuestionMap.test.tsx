// @vitest-environment jsdom
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { QuestionMap } from './QuestionMap'

const ITEMS = [
  { seq: 1, number: 1, text: 'Кто подписал приказ о премии за четвёртый квартал?' },
  { seq: 3, number: 2, text: 'Какие требования Норникель предъявляет к поставщикам?' },
]

/** A phone cannot hold a margin, so the map is a sheet — and a sheet is a dialog. */
function phone() {
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches: false,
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
  phone()
  document.body.innerHTML = ''
  // The jump scrolls the turn into view; a test renderer has no layout to scroll.
  Element.prototype.scrollIntoView = vi.fn()
  window.history.replaceState(null, '', '/')
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('QuestionMap', () => {
  it('counts the questions and keeps the dialogue named only once its title has left', () => {
    const { container, rerender } = render(
      <QuestionMap items={ITEMS} title="Кто подписал приказ" showTitle={false} />,
    )
    expect(screen.getByRole('button', { name: /Вопросы/ })).toHaveTextContent('Вопросы2')
    const name = container.querySelector('p')
    // The line is in place either way, so nothing moves when the name arrives.
    expect(name?.textContent).toBe('Кто подписал приказ')
    expect(name).toHaveAttribute('aria-hidden', 'true')
    expect(name?.className).toContain('opacity-0')

    rerender(<QuestionMap items={ITEMS} title="Кто подписал приказ" showTitle />)
    expect(container.querySelector('p')?.className).toContain('opacity-100')
    // `false` still leaves the name in the tree: the reader who is scrolled past the title
    // is the one who needs it.
    expect(container.querySelector('p')?.getAttribute('aria-hidden')).not.toBe('true')
  })

  it('opens the map as a sheet over the page, with the dialogue in its header', async () => {
    render(<QuestionMap items={ITEMS} title="Кто подписал приказ" showTitle={false} />)
    await userEvent.click(screen.getByRole('button', { name: /Вопросы/ }))

    const sheet = await screen.findByRole('dialog', { name: 'Вопросы диалога' })
    expect(sheet).toHaveTextContent('Кто подписал приказ')
    // Numbered by the dialogue, and each one a link to its turn.
    expect(screen.getAllByRole('link')).toHaveLength(2)
    expect(screen.getByRole('link', { name: ITEMS[1]!.text })).toHaveAttribute('href', '#turn-3')
  })

  it('closes the sheet when the reader jumps, so the turn is not behind it', async () => {
    const turn = document.createElement('div')
    turn.id = 'turn-1'
    document.body.append(turn)
    render(<QuestionMap items={ITEMS} title="Кто подписал приказ" showTitle={false} />)
    await userEvent.click(screen.getByRole('button', { name: /Вопросы/ }))
    await userEvent.click(screen.getByRole('link', { name: ITEMS[0]!.text }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled()
    expect(window.location.hash).toBe('#turn-1')
  })

  it('closes on its own close button', async () => {
    render(<QuestionMap items={ITEMS} title="Кто подписал приказ" showTitle={false} />)
    await userEvent.click(screen.getByRole('button', { name: /Вопросы/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Закрыть вопросы' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })
})
