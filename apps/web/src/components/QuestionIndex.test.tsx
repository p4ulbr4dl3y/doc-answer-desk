// @vitest-environment jsdom
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { QuestionIndex } from './QuestionIndex'

const ITEMS = [
  { seq: 1, number: 1, text: 'Кто подписал приказ о премии за четвёртый квартал?' },
  { seq: 3, number: 2, text: 'Какие требования Норникель предъявляет к поставщикам?' },
  { seq: 5, number: 3, text: 'Что политика говорит о правах коренных народов?' },
]

/** Turns on the page, positioned in window coordinates: `top` is where each starts. */
function placeTurns(tops: Record<number, number>) {
  for (const item of ITEMS) {
    const turn = document.createElement('div')
    turn.id = `turn-${item.seq}`
    const top = tops[item.seq] ?? 5000
    turn.getBoundingClientRect = () => ({ top, bottom: top + 200, height: 200 }) as DOMRect
    document.body.append(turn)
  }
}

beforeEach(() => {
  document.body.innerHTML = ''
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('QuestionIndex', () => {
  it('numbers the questions and prints them as links to their turns', () => {
    placeTurns({})
    render(<QuestionIndex items={ITEMS} />)

    const links = screen.getAllByRole('link')
    expect(links).toHaveLength(3)
    expect(links[0]).toHaveAttribute('href', '#turn-1')
    expect(screen.getByText('1')).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
  })

  it('says which question the reader is in', async () => {
    // The second question has crossed the line under the masthead.
    placeTurns({ 1: -600, 3: 90, 5: 700 })
    render(<QuestionIndex items={ITEMS} />)

    await waitFor(() =>
      expect(screen.getAllByRole('link')[1]).toHaveAttribute('aria-current', 'true'),
    )
    expect(screen.getAllByRole('link')[0]).not.toHaveAttribute('aria-current')
    expect(screen.getAllByRole('link')[2]).not.toHaveAttribute('aria-current')

    // The marker is a rule in the margin, not a fill over the text.
    expect(screen.getAllByRole('link')[1]?.closest('li')).toHaveClass('border-marker')
    expect(screen.getAllByRole('link')[0]?.closest('li')).toHaveClass('border-transparent')
  })

  it('makes the whole line a touch target without stretching the row under a mouse', () => {
    placeTurns({})
    render(<QuestionIndex items={ITEMS} />)

    expect(screen.getAllByRole('link')[0]).toHaveClass('min-h-11', 'md:min-h-7')
  })

  it('follows the reader when the page scrolls', async () => {
    placeTurns({ 1: -600, 3: 400, 5: 900 })
    render(<QuestionIndex items={ITEMS} />)

    await waitFor(() =>
      expect(screen.getAllByRole('link')[0]).toHaveAttribute('aria-current', 'true'),
    )

    // The first turn scrolls away and the third takes its place.
    const tops: Record<number, number> = { 1: -1200, 3: -300, 5: 60 }
    for (const item of ITEMS) {
      const turn = document.getElementById(`turn-${item.seq}`) as HTMLElement
      turn.getBoundingClientRect = () => ({ top: tops[item.seq] ?? 5000 }) as DOMRect
    }
    window.dispatchEvent(new Event('scroll'))

    await waitFor(() =>
      expect(screen.getAllByRole('link')[2]).toHaveAttribute('aria-current', 'true'),
    )
    expect(screen.getAllByRole('link')[0]).not.toHaveAttribute('aria-current')
  })

  it("prints the dialogue's numbering, not the list's", () => {
    // The third page of a dialogue: these questions are the tenth and the eleventh one.
    placeTurns({})
    const later = [
      { seq: 21, number: 10, text: 'Что изменилось в 2026 году?' },
      { seq: 23, number: 11, text: 'Кто отвечает за поставки?' },
    ]
    render(<QuestionIndex items={later} />)

    expect(screen.getByText('10')).toBeInTheDocument()
    expect(screen.getByText('11')).toBeInTheDocument()
    expect(screen.queryByText('1')).not.toBeInTheDocument()
  })

  it('keeps the whole question a hover away when two lines cut it', () => {
    placeTurns({})
    render(<QuestionIndex items={ITEMS} />)

    expect(screen.getAllByRole('link')[0]).toHaveAttribute('title', ITEMS[0]?.text)
  })

  it('scrolls to a question without filling the browser history', async () => {
    placeTurns({})
    const scrolled = vi.fn()
    const turn = document.getElementById('turn-3') as HTMLElement
    turn.scrollIntoView = scrolled
    const replace = vi.spyOn(window.history, 'replaceState')
    const push = vi.spyOn(window.history, 'pushState')

    render(<QuestionIndex items={ITEMS} />)
    await userEvent.click(screen.getAllByRole('link')[1] as HTMLElement)

    expect(scrolled).toHaveBeenCalledWith(expect.objectContaining({ block: 'start' }))
    // Back belongs to the dialogue, not to the last eight questions visited.
    expect(replace).toHaveBeenCalled()
    expect(push).not.toHaveBeenCalled()
  })

  it('keeps the marker off the text on both sides', () => {
    // The block hangs 1rem into the left margin so the numbers stay on the column's edge,
    // and stops at the column on the right so a full line is not flush against its edge.
    placeTurns({ 1: -600 })
    const { container } = render(<QuestionIndex items={ITEMS} />)

    const row = container.querySelector('li')
    expect(row?.className).toContain('-ml-4')
    expect(row?.className).toContain('pl-4')
    expect(row?.className).toContain('pr-4')
    expect(row?.className).not.toContain('-mr-')
  })

  it('holds the questions on one axis when the numbers grow a digit', () => {
    // A gutter narrower than two digits would shift every question under «10» by half a
    // digit, and the rail would read as two columns instead of one.
    placeTurns({})
    render(<QuestionIndex items={ITEMS} />)

    const gutter = screen.getByText('1')
    expect(gutter).toHaveClass('min-w-4', 'text-right', 'numeric')
  })

  it('marks the row under the keyboard the way it marks the question being read', async () => {
    placeTurns({ 1: -600, 3: 90, 5: 700 })
    const { container } = render(<QuestionIndex items={ITEMS} />)

    const rows = [...container.querySelectorAll('li')]
    // The marker belongs to the second question; the keyboard walks to the third.
    await waitFor(() => expect(rows[1]).toHaveClass('border-marker'))
    await userEvent.tab()
    await userEvent.tab()
    await userEvent.tab()

    expect(rows[2]?.className).toContain("has-[:focus-visible]:ring-2")
    expect(rows[0]?.className).toContain("has-[:focus-visible]:ring-inset")
  })

  it('takes no surface under the pointer, only ink', () => {
    // A hover tint as strong as the marker's fill would make the hovered question look more
    // «current» than the one the reader is actually in (DESIGN §5).
    placeTurns({})
    render(<QuestionIndex items={ITEMS} />)

    for (const link of screen.getAllByRole('link')) {
      expect(link.className).not.toContain('bg-rule')
      expect(link).toHaveClass('can-hover:text-ink')
    }
  })

  it('fades the edge that hides more questions', () => {
    // A scrollbar on a Mac is an overlay that appears only while the wheel moves, so the
    // cut has to be said with something that stays. jsdom reports every box as empty.
    vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(800)
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(400)
    placeTurns({ 1: -600 })
    const { container } = render(<QuestionIndex items={ITEMS} />)

    const shaded = container.querySelector('.scroll-shade')
    expect(shaded?.tagName).toBe('OL')
    vi.restoreAllMocks()
  })

  it('names the dialogue with the one line it has, only once the title is gone', () => {
    placeTurns({})
    const { container, rerender } = render(
      <QuestionIndex items={ITEMS} title="Кто подписал приказ о премии" />,
    )
    // The column still prints the dialogue's name at the top: the rail says what it is.
    expect(container.querySelector('nav > p')?.textContent).toBe('Вопросы')

    rerender(<QuestionIndex items={ITEMS} title="Кто подписал приказ о премии" showTitle />)
    const line = container.querySelector('nav > p')
    expect(line?.textContent).toBe('Кто подписал приказ о премии')
    // One line of chrome either way: the swap cannot move the questions under it.
    expect(line).toHaveClass('truncate')
    expect(line).toHaveClass('leading-4')
    expect(container.querySelector('.rule-label')).toBeNull()
  })

  it('scrolls inside itself so it can stay beside the text it indexes', () => {
    placeTurns({})
    const { container } = render(<QuestionIndex items={ITEMS} />)

    const list = container.querySelector('ol')
    expect(list).toHaveClass('max-h-[calc(100dvh-9rem)]')
    expect(list).toHaveClass('overflow-y-auto')
    // The name of the index stays outside its own scroll area.
    expect(container.querySelector('nav > p')?.textContent).toBe('Вопросы')
  })
})
