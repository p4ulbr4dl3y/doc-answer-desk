import { describe, expect, it } from 'vitest'

import { hasSelection } from './selection'

/** Подделка `Selection`: читаем только два поля, и оба — то, на что смотрит правило. */
function selection(text: string, collapsed = false): Selection {
  return { isCollapsed: collapsed, toString: () => text } as Selection
}

describe('hasSelection', () => {
  it('видит выделенный текст', () => {
    expect(hasSelection(selection('96 400'))).toBe(true)
  })

  it('не считает выделением пустое место между словами', () => {
    // Двойной клик по пробелу оставляет выделение из одних пробелов: переходить по нему
    // в документ — не то, чего человек хотел, но и не выделение.
    expect(hasSelection(selection('   '))).toBe(false)
  })

  it('не считает выделением схлопнутый курсор', () => {
    expect(hasSelection(selection('', true))).toBe(false)
  })

  it('не падает без DOM', () => {
    expect(hasSelection(null)).toBe(false)
    expect(hasSelection(undefined)).toBe(false)
  })
})
