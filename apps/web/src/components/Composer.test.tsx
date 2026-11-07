// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { Composer } from './Composer'

const idle = { value: '', onChange: vi.fn(), onSubmit: vi.fn(), pending: false }

describe('Composer', () => {
  it('puts the way out where the send button was while the answer runs', () => {
    render(<Composer {...idle} pending onCancel={vi.fn()} />)

    // The visible word is the accessible name (WCAG 2.5.3); the tooltip carries the rest.
    const stop = screen.getByRole('button', { name: 'Стоп' })
    expect(stop).toHaveTextContent('Стоп')
    expect(stop).toHaveAttribute('title', 'Остановить ответ')
    // The wait has one action and no second progress line: the stage list above the answer
    // says what is happening, and a clock here counted the same seconds again.
    expect(screen.queryByText('Отвечаю…')).not.toBeInTheDocument()
    expect(screen.queryByText(/Ищу ответ…/)).not.toBeInTheDocument()
  })

  it('keeps the field in place and drops only its invitation', () => {
    render(<Composer {...idle} placeholder="Например: какие сроки оплаты?" pending />)

    // The field stays — a panel that comes and goes moves the control the reader aims at —
    // but it is closed and no longer invites a question the send button would refuse.
    const field = screen.getByRole('textbox', { name: 'Вопрос' })
    expect(field).toBeDisabled()
    expect(field).toHaveAttribute('placeholder', '')
    expect(screen.queryByPlaceholderText('Например: какие сроки оплаты?')).not.toBeInTheDocument()
    expect(screen.getByText('Следующий вопрос — после ответа.')).toBeInTheDocument()
    // Nothing to submit while the wait runs: the only action is the way out of it.
    expect(screen.queryByRole('button', { name: 'Спросить' })).not.toBeInTheDocument()
  })

  it('sends when idle', () => {
    render(<Composer {...idle} />)
    expect(screen.getByRole('button', { name: 'Спросить' })).toBeInTheDocument()
  })

  it('keeps the send control mounted while the answer runs', () => {
    const onSubmit = vi.fn()
    const onCancel = vi.fn()
    render(<Composer {...idle} onSubmit={onSubmit} pending onCancel={onCancel} />)

    // The two controls trade `hidden` instead of replacing each other: a submit button that
    // appears inside the stop button's own click is what Chromium treats as the click target
    // afterwards, and the form would send the question the reader just stopped.
    expect(screen.getByText('Спросить')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Стоп' }))
    expect(onCancel).toHaveBeenCalledTimes(1)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('gives the field its focus back when the answer ends', () => {
    const { rerender } = render(<Composer {...idle} pending />)
    const field = screen.getByRole('textbox', { name: 'Вопрос' })
    // A disabled control cannot hold focus: the browser has already dropped it.
    expect(field).toBeDisabled()

    rerender(<Composer {...idle} pending={false} />)

    // The next question starts where the reader left off, without scrolling the page.
    expect(field).toHaveFocus()
  })
})
