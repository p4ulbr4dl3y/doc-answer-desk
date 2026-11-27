// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useRef } from 'react'
import { describe, expect, it, vi } from 'vitest'

import { useDismiss } from './useDismiss'

function Menu({ open, onDismiss }: { open: boolean; onDismiss: () => void }) {
  const panel = useRef<HTMLDivElement>(null)
  useDismiss(open, onDismiss, [panel])
  return (
    <div>
      <div ref={panel} data-testid="panel">
        панель
      </div>
      <button type="button">вне</button>
    </div>
  )
}

describe('useDismiss', () => {
  it('closes on a press outside and lets that press do its own work', async () => {
    const onDismiss = vi.fn()
    const reached = vi.fn()
    render(<Menu open onDismiss={onDismiss} />)
    screen.getByRole('button', { name: 'вне' }).addEventListener('click', reached)

    await userEvent.click(screen.getByRole('button', { name: 'вне' }))

    expect(onDismiss).toHaveBeenCalledTimes(1)
    // The press is not spent on the menu: this is what an overlay sheet gets wrong.
    expect(reached).toHaveBeenCalledTimes(1)
  })

  it('leaves a press inside alone', async () => {
    const onDismiss = vi.fn()
    render(<Menu open onDismiss={onDismiss} />)

    await userEvent.click(screen.getByTestId('panel'))

    expect(onDismiss).not.toHaveBeenCalled()
  })

  it('is not listening while closed', async () => {
    const onDismiss = vi.fn()
    render(<Menu open={false} onDismiss={onDismiss} />)

    await userEvent.click(screen.getByRole('button', { name: 'вне' }))

    expect(onDismiss).not.toHaveBeenCalled()
  })
})
