// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { act } from 'react'
import { describe, expect, it, vi } from 'vitest'

import { ActionsMenu } from './ActionsMenu'

const ITEMS = [
  { label: 'Первый', onSelect: vi.fn(), groupLabel: 'Группа' },
  { label: 'Второй', onSelect: vi.fn() },
]

describe('ActionsMenu', () => {
  it('moves with the arrows after the menu was opened with a mouse', async () => {
    // The arrows used to be wired to the list the key landed on. Once focus was on an item,
    // the keydown arrived at the item and never at the list, so a mouse-opened menu answered
    // ArrowDown once and then stopped. The handler lives on the panel now.
    render(<ActionsMenu label="Действия" items={ITEMS} />)

    await userEvent.click(screen.getByRole('button', { name: 'Действия' }))
    const [first, second] = screen.getAllByRole('menuitem')

    await act(async () => first?.focus())
    expect(first).toHaveFocus()
    await userEvent.keyboard('{ArrowDown}')
    expect(second).toHaveFocus()
    await userEvent.keyboard('{ArrowDown}')
    expect(first).toHaveFocus()
    await userEvent.keyboard('{ArrowUp}')
    expect(second).toHaveFocus()
  })

  it('draws the panel at the top of the document, where no pane can cut it', async () => {
    // The menu used to hang inside its own column. In "Скан и текст" that column scrolls,
    // so it cut the panel at its edge: of every label the reader saw half.
    render(<ActionsMenu label="Действия" items={ITEMS} />)

    await userEvent.click(screen.getByRole('button', { name: 'Действия' }))

    const panel = screen.getByRole('menu', { name: 'Действия' }).parentElement
    expect(panel?.parentElement).toBe(document.body)
    expect(panel?.style.position).toBe('fixed')
  })

  it('gives a group a heading and a rule, and neither is a menu command', async () => {
    render(<ActionsMenu label="Действия" items={ITEMS} />)

    await userEvent.click(screen.getByRole('button', { name: 'Действия' }))

    expect(screen.getByRole('menu', { name: 'Действия' })).toBeInTheDocument()
    // One heading over the first item; no rule above it, because there is nothing to divide.
    expect(screen.getByText('Группа')).toBeInTheDocument()
    expect(screen.queryByRole('separator')).not.toBeInTheDocument()
    expect(screen.getAllByRole('menuitem')).toHaveLength(2)
  })
})
