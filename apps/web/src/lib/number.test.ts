import { describe, expect, it } from 'vitest'

import { decimalsOf, isNumericCell, isPercent, readNumber } from './number'

describe('readNumber', () => {
  it('reads the money a Russian document prints', () => {
    expect(readNumber('120 000 руб.')).toEqual({ kind: 'value', value: 120_000 })
    expect(readNumber('45 700,50 ₽')).toEqual({ kind: 'value', value: 45_700.5 })
    expect(readNumber('1 000 000 тыс. руб.')).toEqual({ kind: 'value', value: 1_000_000_000 })
    expect(readNumber('5 млн руб.')).toEqual({ kind: 'value', value: 5_000_000 })
  })

  it('reads a loss in brackets and a signed value as the number it is', () => {
    expect(readNumber('(12 000)')).toEqual({ kind: 'value', value: -12_000 })
    expect(readNumber('−500')).toEqual({ kind: 'value', value: -500 })
    expect(readNumber('+7 000')).toEqual({ kind: 'value', value: 7000 })
  })

  it('keeps a dash apart from a word, because a column of sums has both', () => {
    // "—" and "н/д" mean "there was no number": a spreadsheet that writes them as text
    // breaks the column it fills, and a reader cannot tell them from prose either.
    expect(readNumber('—').kind).toBe('empty')
    expect(readNumber('н/д').kind).toBe('empty')
    expect(readNumber('нет').kind).toBe('empty')
  })

  it('refuses a sentence that happens to begin with a number', () => {
    expect(readNumber('2025 год').kind).toBe('text')
    expect(readNumber('Наименование').kind).toBe('text')
    // A unit that is a whole word after the value is a sentence about a quantity, not a
    // quantity: the unit list is a currency list, and "упаковок" is not on it.
    expect(readNumber('5 млн упаковок').kind).toBe('text')
    expect(isNumericCell('шт.')).toBe(false)
  })

  it('keeps the decimals a value was written with', () => {
    expect(decimalsOf('45 700,50 ₽')).toBe(2)
    expect(decimalsOf('12,5%')).toBe(1)
    expect(decimalsOf('120 000')).toBe(0)
    expect(isPercent('12,5%')).toBe(true)
    expect(isPercent('120 000 руб.')).toBe(false)
  })
})
