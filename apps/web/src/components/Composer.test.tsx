// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { Composer } from './Composer'

const idle = { value: '', onChange: vi.fn(), onSubmit: vi.fn(), pending: false }

function renderWithQuery(ui: React.ReactElement) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
}

describe('Composer', () => {
  it('puts the way out where the send button was while the answer runs', () => {
    render(<Composer {...idle} pending onCancel={vi.fn()} />)

    // The square is decorative; the action keeps its name and the tooltip explains it.
    const stop = screen.getByRole('button', { name: 'Стоп' })
    expect(stop.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    expect(stop).toHaveAttribute('title', 'Остановить ответ')
    expect(stop).toHaveClass('w-11', 'md:w-9')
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

  it('shows work, not a dead stop action, when no cancel handler exists', () => {
    render(<Composer {...idle} pending />)
    expect(screen.queryByRole('button', { name: 'Стоп', hidden: true })).toBeNull()
    const waiting = screen.getByRole('button', { name: 'Отвечаю…' })
    expect(waiting).toBeDisabled()
    expect(waiting).toHaveAttribute('aria-busy', 'true')
  })

  it('keeps the send control mounted while the answer runs', () => {
    const onSubmit = vi.fn()
    const onCancel = vi.fn()
    render(<Composer {...idle} onSubmit={onSubmit} pending onCancel={onCancel} />)

    // The two controls trade `hidden` instead of replacing each other: a submit button that
    // appears inside the stop button's own click is what Chromium treats as the click target
    // afterwards, and the form would send the question the reader just stopped.
    const send = screen.getByLabelText('Спросить')
    expect(send).not.toBeVisible()
    expect(send).toHaveClass('w-11', 'md:w-9')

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

  it('renders clean toolbar layout with attach and thinking mode toggle on the left, submit on the right', () => {
    const docs = [{ id: 'doc-1', name: 'Устав' }]
    render(<Composer {...idle} documents={docs} />)

    // Left block items: Attach button and Thinking mode toggle
    const attachButton = screen.getByRole('button', { name: 'Прикрепить' })
    expect(attachButton).toBeInTheDocument()

    const thinkingButton = screen.getByRole('button', { name: /Мышление:\s*авто/i })
    expect(thinkingButton).toBeInTheDocument()
    expect(thinkingButton).toHaveAttribute('aria-haspopup', 'menu')
    expect(thinkingButton).toHaveAttribute('aria-expanded', 'false')

    // Right block items: Submit only (no Settings button in input)
    expect(screen.queryByRole('button', { name: 'Настройки' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Спросить' })).toBeInTheDocument()
  })

  it('toggles strict document filter inside attach popover when documents are selected', () => {
    const docs = [
      { id: 'doc-1', name: 'Устав' },
      { id: 'doc-2', name: 'Приказ' },
    ]
    const onStrictChange = vi.fn()
    renderWithQuery(
      <Composer
        {...idle}
        documents={docs}
        selected={[{ id: 'doc-1', name: 'Устав' }]}
        strict={true}
        onStrictChange={onStrictChange}
      />,
    )

    // Open attach panel
    const attachButton = screen.getByRole('button', { name: 'Прикрепить' })
    fireEvent.click(attachButton)

    const checkbox = screen.getByRole('checkbox', { name: 'Только по выбранным документам' })
    expect(checkbox).toBeInTheDocument()
    expect(checkbox).toBeChecked()

    fireEvent.click(checkbox)
    expect(onStrictChange).toHaveBeenCalledWith(false)
  })

  it('opens thinking mode popover and allows selecting a mode', () => {
    const onThinkingChange = vi.fn()
    render(<Composer {...idle} onThinkingChange={onThinkingChange} />)

    const toggle = screen.getByRole('button', { name: /Мышление:\s*авто/i })
    fireEvent.click(toggle)

    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const menu = screen.getByRole('menu', { name: 'Режим мышления' })
    expect(menu).toBeInTheDocument()

    // 3 options with labels and descriptions
    const radios = screen.getAllByRole('menuitemradio')
    expect(radios).toHaveLength(3)

    expect(radios[0]).toHaveTextContent('авто (рекомендуется)')
    expect(radios[0]).toHaveTextContent('быстрый ответ, рассуждения при сомнениях')
    expect(radios[0]).toHaveAttribute('aria-checked', 'true')

    expect(radios[1]).toHaveTextContent('включено')
    expect(radios[1]).toHaveTextContent('глубокий анализ каждого вопроса')
    expect(radios[1]).toHaveAttribute('aria-checked', 'false')

    expect(radios[2]).toHaveTextContent('выключено')
    expect(radios[2]).toHaveTextContent('быстрый ответ без рассуждений')
    expect(radios[2]).toHaveAttribute('aria-checked', 'false')

    // Select "включено" ('on')
    const onOption = radios[1]
    if (!onOption) throw new Error('thinking option missing')
    fireEvent.click(onOption)
    expect(onThinkingChange).toHaveBeenCalledWith('on')
    expect(screen.queryByRole('menu', { name: 'Режим мышления' })).not.toBeInTheDocument()
  })

  it('respects controlled thinking prop and closes popover on Escape', () => {
    render(<Composer {...idle} thinking="off" />)

    const toggle = screen.getByRole('button', { name: /Мышление:\s*выкл/i })
    expect(toggle).toBeInTheDocument()

    fireEvent.click(toggle)
    const menu = screen.getByRole('menu', { name: 'Режим мышления' })
    expect(menu).toBeInTheDocument()

    const offRadio = screen.getByRole('menuitemradio', { name: /выключено/i })
    expect(offRadio).toHaveAttribute('aria-checked', 'true')

    fireEvent.keyDown(menu, { key: 'Escape' })
    expect(screen.queryByRole('menu', { name: 'Режим мышления' })).not.toBeInTheDocument()
  })
})
