// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { TokenScreen } from './TokenScreen'

vi.mock('@/api/client', () => ({ meWith: vi.fn(async () => ({ kind: 'token', scopes: ['ask'] })) }))
vi.mock('@/lib/session', () => ({
  refreshSession: vi.fn(async (candidate?: string) => candidate ?? null),
}))

function gate() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TokenScreen />
    </QueryClientProvider>,
  )
}

afterEach(cleanup)

describe('the key gate', () => {
  // The visible field label was removed as noise, so the accessible name is now the only
  // thing naming the input. Losing it would leave a password box with no name at all.
  it('keeps a name for the field after the visible label went away', () => {
    gate()
    expect(screen.getByLabelText('Ключ доступа')).toBeDefined()
  })

  it('does not offer to continue with an empty field', () => {
    gate()
    expect(screen.getByRole('button', { name: 'Войти по ключу' }).hasAttribute('disabled')).toBe(true)
  })

  it('offers to continue once there is something to send', async () => {
    gate()
    await userEvent.type(screen.getByLabelText('Ключ доступа'), 'demo')
    expect(screen.getByRole('button', { name: 'Войти по ключу' }).hasAttribute('disabled')).toBe(false)
  })

  it('lets the reader look at the key before believing it', async () => {
    gate()
    const field = screen.getByLabelText('Ключ доступа') as HTMLInputElement
    // Nothing to check in an empty field, so the offer is absent until there is a paste.
    expect(screen.queryByRole('button', { name: 'Показать' })).toBeNull()

    await userEvent.type(field, 'ocr_demo')
    expect(field.type).toBe('password')
    await userEvent.click(screen.getByRole('button', { name: 'Показать' }))
    // A paste that lost its tail looks exactly like a wrong key; this is the only way to tell.
    expect(field.type).toBe('text')
    const hide = screen.getByRole('button', { name: 'Скрыть' })
    expect(hide).toHaveAttribute('aria-pressed', 'true')
    expect(hide).toHaveAttribute('title', 'Скрыть ключ доступа')
    expect(hide.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    expect(field).toHaveFocus()
  })

  it('puts the caret back in the field when the key is refused', async () => {
    const { meWith } = await import('@/api/client')
    vi.mocked(meWith).mockRejectedValueOnce(Object.assign(new Error('nope'), { status: 401 }))
    gate()
    const field = screen.getByLabelText('Ключ доступа')
    await userEvent.type(field, 'ocr_wrong{Enter}')

    // The next move is fixing the key, so the caret waits where the fix happens.
    expect(document.activeElement).toBe(field)
    expect(field.getAttribute('aria-invalid')).toBe('true')
  })
})
