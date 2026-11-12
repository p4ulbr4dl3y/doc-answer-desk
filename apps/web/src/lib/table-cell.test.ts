import { describe, expect, it } from 'vitest'

import { cellText, numericClass } from './table-cell'

describe('numericClass', () => {
  it('aligns a value to the right and leaves prose to the left', () => {
    expect(numericClass('px-3', '120 000 руб.')).toBe('px-3 text-right tabular-nums')
    expect(numericClass('px-3', 'Аренда')).toBe('px-3')
  })

  it('keeps a cell with kopecks on one line', () => {
    // Two decimals line up by themselves only if the line does not wrap between them.
    expect(numericClass('px-3', '45 700,50 ₽')).toContain('whitespace-nowrap')
    expect(numericClass('px-3', '120 000')).not.toContain('whitespace-nowrap')
  })
})

describe('cellText', () => {
  it('holds a short cell on one line on a phone and wraps a long one everywhere', () => {
    expect(cellText('Номенклатура')).toContain('max-md:whitespace-pre')
    expect(cellText('длинное описание позиции в договоре аренды')).not.toContain(
      'max-md:whitespace-pre',
    )
    expect(cellText('любая')).toContain('break-words')
  })
})
