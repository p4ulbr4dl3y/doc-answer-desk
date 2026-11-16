// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { describe, expect, it, vi } from 'vitest'

import type { PageBlock } from '@/api/types'

import { ScanBlocks } from './ScanBlocks'

function block(id: string, text: string): PageBlock {
  return {
    block_id: id,
    kind: 'paragraph',
    tight: false,
    type: 'text',
    text,
    text_plain: text,
    bbox: [0, 0, 10, 10],
    tables: [],
  }
}

const BOXES = [
  {
    block: block('b1', 'Оплата в течение 30 дней'),
    rect: { x: 0.1, y: 0.1, width: 0.2, height: 0.1 },
  },
  {
    block: block('b2', 'Подписи сторон'),
    rect: { x: 0.4, y: 0.4, width: 0.5, height: 0.1 },
  },
]

function renderBlocks(overrides: Partial<ComponentProps<typeof ScanBlocks>> = {}) {
  const onPick = vi.fn()
  render(
    <ScanBlocks
      boxes={BOXES}
      active={new Set<string>()}
      onPick={onPick}
      onHover={vi.fn()}
      onLeave={vi.fn()}
      {...overrides}
    />,
  )
  return { onPick }
}

describe('the geometry over a scan', () => {
  it('is one tab stop, not one per block', () => {
    renderBlocks()

    expect(screen.getByRole('button', { name: 'Оплата в течение 30 дней' })).toHaveAttribute(
      'tabindex',
      '0',
    )
    expect(screen.getByRole('button', { name: 'Подписи сторон' })).toHaveAttribute('tabindex', '-1')
  })

  it('walks the page with the arrows and opens the block under the keyboard', () => {
    const { onPick } = renderBlocks()
    const first = screen.getByRole('button', { name: 'Оплата в течение 30 дней' })
    first.focus()

    fireEvent.keyDown(first, { key: 'ArrowRight' })
    const second = screen.getByRole('button', { name: 'Подписи сторон' })
    expect(second).toHaveAttribute('tabindex', '0')

    // Space is the keyboard's click: the block opens in the card a pointer opens.
    fireEvent.keyDown(second, { key: ' ' })
    expect(onPick).toHaveBeenCalledWith(BOXES[1])
  })

  it('says which block is open', () => {
    renderBlocks({ pinnedId: 'b2' })

    expect(screen.getByRole('button', { name: 'Подписи сторон' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    expect(screen.getByRole('button', { name: 'Оплата в течение 30 дней' })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
  })
})
