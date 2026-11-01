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
    // The wait has one timer and one action; a disabled "Отвечаю…" said the same thing
    // and left the reader with nothing to press.
    expect(screen.queryByText('Отвечаю…')).not.toBeInTheDocument()
    expect(screen.getByText(/Ищу ответ…/)).toBeInTheDocument()
  })

  it('sends when idle', () => {
    render(<Composer {...idle} />)
    expect(screen.getByRole('button', { name: 'Спросить' })).toBeInTheDocument()
  })
})
