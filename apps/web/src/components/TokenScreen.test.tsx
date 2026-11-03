// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { TokenScreen } from './TokenScreen'

vi.mock('@/api/client', () => ({ meWith: vi.fn(async () => ({ kind: 'token', scopes: ['ask'] })) }))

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
    expect(screen.getByRole('button', { name: 'Продолжить' }).hasAttribute('disabled')).toBe(true)
  })

  it('offers to continue once there is something to send', async () => {
    gate()
    await userEvent.type(screen.getByLabelText('Ключ доступа'), 'demo')
    expect(screen.getByRole('button', { name: 'Продолжить' }).hasAttribute('disabled')).toBe(false)
  })
})
