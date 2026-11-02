// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { MeResponse } from '@/api/types'
import { AccountPanel } from '@/components/AccountPanel'

const token = { kind: 'token', scopes: ['ask', 'search'] } as MeResponse
const local = { kind: 'local', scopes: [] } as MeResponse

function panel(me: MeResponse | undefined, onSignOut = vi.fn(), onTheme = vi.fn()) {
  render(
    <AccountPanel
      me={me}
      pref="system"
      onTheme={onTheme}
      onSignOut={onSignOut}
      onClose={vi.fn()}
    />,
  )
  return { onSignOut, onTheme }
}

describe('the global panel', () => {
  it('prints no heading over a key that works', () => {
    panel(token)
    expect(screen.queryByText('Ключ доступа')).toBeNull()
  })

  it('explains why there is no exit row when the server runs without a key', () => {
    panel({ kind: 'local', scopes: [] } as MeResponse)
    expect(screen.getByText('Локальный доступ без ключа')).toBeDefined()
  })

  it('offers the way out only when there is a key to give up', () => {
    panel(local)
    expect(screen.queryByRole('menuitem', { name: 'Выйти из сессии' })).toBeNull()
  })

  it('asks a second time, with different words, before it forgets the key', async () => {
    const user = userEvent.setup()
    const { onSignOut } = panel(token)

    await user.click(screen.getByRole('menuitem', { name: 'Выйти из сессии' }))

    // Nothing has happened yet: the second step says what the reader is about to lose.
    expect(onSignOut).not.toHaveBeenCalled()
    expect(screen.getByText('Ключ будет забыт. Войти снова можно только с ним.')).toBeDefined()

    await user.click(screen.getByRole('button', { name: 'Остаться' }))
    expect(screen.getByRole('menuitem', { name: 'Выйти из сессии' })).toBeDefined()
    expect(onSignOut).not.toHaveBeenCalled()

    await user.click(screen.getByRole('menuitem', { name: 'Выйти из сессии' }))
    await user.click(screen.getByRole('button', { name: 'Выйти' }))
    expect(onSignOut).toHaveBeenCalledTimes(1)
  })

  it('changes the room', async () => {
    const user = userEvent.setup()
    const { onTheme } = panel(token)
    await user.click(screen.getByRole('menuitemradio', { name: /Тёмная/ }))
    expect(onTheme).toHaveBeenCalledWith('dark')
  })
})
