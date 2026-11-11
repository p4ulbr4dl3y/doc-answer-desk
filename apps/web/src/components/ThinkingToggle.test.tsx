// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ThinkingToggle } from './ThinkingToggle'

describe('ThinkingToggle', () => {
  it('renders with default auto mode', () => {
    render(<ThinkingToggle />)
    const button = screen.getByRole('button', { name: /Мышление:\s*авто/i })
    expect(button).toBeInTheDocument()
    expect(button).toHaveAttribute('aria-haspopup', 'menu')
    expect(button).toHaveAttribute('aria-expanded', 'false')
  })

  it('supports keyboard navigation through arrow keys, home and end', () => {
    const onChange = vi.fn()
    render(<ThinkingToggle onChange={onChange} />)

    const button = screen.getByRole('button', { name: /Мышление:\s*авто/i })
    fireEvent.click(button)

    const menu = screen.getByRole('menu', { name: 'Режим мышления' })
    const items = screen.getAllByRole('menuitemradio')
    expect(items).toHaveLength(3)

    // Items are: 0: auto, 1: on, 2: off
    // Auto is selected by default and should receive focus
    expect(items[0]).toHaveFocus()

    // ArrowDown -> item 1 (on)
    fireEvent.keyDown(menu, { key: 'ArrowDown' })
    expect(items[1]).toHaveFocus()

    // ArrowDown -> item 2 (off)
    fireEvent.keyDown(menu, { key: 'ArrowDown' })
    expect(items[2]).toHaveFocus()

    // ArrowDown wraps -> item 0 (auto)
    fireEvent.keyDown(menu, { key: 'ArrowDown' })
    expect(items[0]).toHaveFocus()

    // ArrowUp wraps -> item 2 (off)
    fireEvent.keyDown(menu, { key: 'ArrowUp' })
    expect(items[2]).toHaveFocus()

    // Home -> item 0 (auto)
    fireEvent.keyDown(menu, { key: 'Home' })
    expect(items[0]).toHaveFocus()

    // End -> item 2 (off)
    fireEvent.keyDown(menu, { key: 'End' })
    expect(items[2]).toHaveFocus()

    // Select off
    const offOption = items[2]
    if (!offOption) throw new Error('thinking option missing')
    fireEvent.click(offOption)
    expect(onChange).toHaveBeenCalledWith('off')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })

  it('closes on outside click and on Tab key', () => {
    render(
      <div>
        <div data-testid="outside">Outside</div>
        <ThinkingToggle />
      </div>,
    )

    const button = screen.getByRole('button', { name: /Мышление:\s*авто/i })
    fireEvent.click(button)
    expect(screen.getByRole('menu', { name: 'Режим мышления' })).toBeInTheDocument()

    // Outside click
    fireEvent.pointerDown(screen.getByTestId('outside'))
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()

    // Reopen and Tab
    fireEvent.click(button)
    const menu = screen.getByRole('menu', { name: 'Режим мышления' })
    expect(menu).toBeInTheDocument()
    fireEvent.keyDown(menu, { key: 'Tab' })
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })
})
