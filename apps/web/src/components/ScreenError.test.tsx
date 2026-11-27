// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/errors'

import { ScreenError } from './ScreenError'

describe('ScreenError', () => {
  it('says the screen is broken and gives the cause once', () => {
    render(<ScreenError error={new TypeError('x is not a function')} reset={vi.fn()} />)

    // The verdict is the screen's own; the cause is printed under it, and once — a page
    // that says "something went wrong" twice in the same box reads like two failures.
    expect(screen.getByText('Экран не отрисовался')).toBeVisible()
    expect(screen.getByText('Не удалось выполнить действие. Попробуйте ещё раз.')).toBeVisible()
    expect(screen.getAllByText(/Не удалось выполнить действие/)).toHaveLength(1)
  })

  it('names a failure the server explained', () => {
    render(
      <ScreenError
        error={new ApiError('forbidden', { code: 'Forbidden', status: 403 })}
        reset={vi.fn()}
      />,
    )

    expect(screen.getByText('Ваш доступ не включает это действие.')).toBeVisible()
  })

  it('offers the one act that can change the answer', async () => {
    const reset = vi.fn()
    render(<ScreenError error={new Error('boom')} reset={reset} />)

    await userEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(reset).toHaveBeenCalledOnce()
  })

  it('announces itself as an alert, so a reader who is already on the page hears it', () => {
    render(<ScreenError error={new Error('boom')} reset={vi.fn()} />)

    expect(screen.getByRole('alert')).toBeVisible()
  })
})
