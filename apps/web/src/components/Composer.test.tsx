// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { Composer } from './Composer'

const idle = { value: '', onChange: vi.fn(), onSubmit: vi.fn(), pending: false }

describe('Composer', () => {
  it('puts the way out where the send button was while the answer runs', () => {
    render(<Composer {...idle} pending onCancel={vi.fn()} />)

    const stop = screen.getByRole('button', { name: 'Остановить ответ' })
    expect(stop).toHaveTextContent('Стоп')
    // The wait has one action and no second progress line: the stage list above the answer
    // says what is happening, and a clock here counted the same seconds again.
    expect(screen.queryByText('Отвечаю…')).not.toBeInTheDocument()
    expect(screen.queryByText(/Ищу ответ…/)).not.toBeInTheDocument()
  })

  it('is not a form while the answer runs', () => {
    render(<Composer {...idle} placeholder="Например: какие сроки оплаты?" pending />)

    // The field is gone, so the placeholder cannot invite a question the send button
    // would refuse anyway.
    expect(screen.queryByRole('textbox', { name: 'Вопрос' })).not.toBeInTheDocument()
    expect(screen.queryByPlaceholderText('Например: какие сроки оплаты?')).not.toBeInTheDocument()
    expect(screen.getByText('Следующий вопрос — после ответа.')).toBeInTheDocument()
    // Nothing to submit while the wait runs: the only action is the way out of it.
    expect(screen.queryByRole('button', { name: 'Спросить' })).not.toBeInTheDocument()
  })

  it('sends when idle', () => {
    render(<Composer {...idle} />)
    expect(screen.getByRole('button', { name: 'Спросить' })).toBeInTheDocument()
  })
})
