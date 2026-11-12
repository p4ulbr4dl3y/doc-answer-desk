// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { FindBar } from './FindBar'

function bar(overrides: Partial<Parameters<typeof FindBar>[0]> = {}) {
  const onJump = vi.fn()
  const onClose = vi.fn()
  render(
    <FindBar
      query="оплата"
      hits={3}
      hit={0}
      onQuery={() => {}}
      onJump={onJump}
      onClose={onClose}
      {...overrides}
    />,
  )
  return { onJump, onClose }
}

describe('FindBar', () => {
  it('names the arrows instead of printing only their glyphs', () => {
    bar()

    expect(screen.getByRole('button', { name: 'Предыдущее совпадение' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Следующее совпадение' })).toBeInTheDocument()
    expect(screen.getByText('1 из 3')).toBeInTheDocument()
  })

  it('jumps with Enter and goes back with Shift+Enter', () => {
    const { onJump } = bar()
    const field = screen.getByRole('searchbox', {
      name: 'Найти в тексте документа, включая таблицы',
    })

    fireEvent.keyDown(field, { key: 'Enter' })
    expect(onJump).toHaveBeenLastCalledWith(1)

    fireEvent.keyDown(field, { key: 'Enter', shiftKey: true })
    expect(onJump).toHaveBeenLastCalledWith(-1)
  })

  it('does not jump when nothing matched, and still closes on Escape', () => {
    const { onJump, onClose } = bar({ query: 'нет', hits: 0 })
    const field = screen.getByRole('searchbox', {
      name: 'Найти в тексте документа, включая таблицы',
    })

    fireEvent.keyDown(field, { key: 'Enter' })
    expect(onJump).not.toHaveBeenCalled()

    fireEvent.keyDown(field, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(screen.getByText('не найдено')).toBeInTheDocument()
  })
})

describe('FindBar, an honest count', () => {
  it('says the count is about the shown pages when only a window is loaded', () => {
    // A window of two pages out of a hundred used to answer "3 из 3" about the whole
    // document: a number the reader could disprove by scrolling.
    bar({ windowed: true })

    expect(screen.getByText('1 из 3')).toBeInTheDocument()
    expect(screen.getByText('на этих страницах')).toBeInTheDocument()
  })

  it('says nothing about pages when the whole document is loaded', () => {
    bar()

    expect(screen.queryByText('на этих страницах')).not.toBeInTheDocument()
  })

  it('names the tables among the places it searches', () => {
    // A reader who searched a table's own word and got "не найдено" had no way to know the
    // search was only reading prose.
    bar({ query: '', hits: 0 })

    expect(screen.getByRole('searchbox')).toHaveAttribute(
      'placeholder',
      'Найти в тексте и таблицах',
    )
  })
})
