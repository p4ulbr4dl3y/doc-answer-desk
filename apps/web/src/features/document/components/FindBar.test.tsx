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

describe('FindBar, a dead end gives the field its room back', () => {
  it('leaves the whole capsule to the word when the row below answers for it', () => {
    // «не найдено» and two dead arrows left the field zero pixels wide on a 320px phone:
    // the reader could not see the word they were told was not there. The row under the
    // strip says it once, in words, and offers the corpus.
    bar({ query: 'нет', hits: 0, deadEnd: true })

    expect(screen.getByRole('searchbox')).toHaveValue('нет')
    expect(screen.queryByText('не найдено')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Следующее совпадение' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Предыдущее совпадение' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Закрыть поиск' })).toBeInTheDocument()
  })

  it('keeps the arrows while there is something to walk through', () => {
    bar({ query: 'договор', hits: 3 })

    expect(screen.getByRole('button', { name: 'Следующее совпадение' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Предыдущее совпадение' })).toBeEnabled()
  })

  it('ignores Enter while IME composition is active', () => {
    const { onJump } = bar({ query: 'договор', hits: 3 })
    const field = screen.getByRole('searchbox', {
      name: 'Найти в тексте документа, включая таблицы',
    })

    fireEvent.keyDown(field, { key: 'Enter', isComposing: true })
    expect(onJump).not.toHaveBeenCalled()
  })
})
