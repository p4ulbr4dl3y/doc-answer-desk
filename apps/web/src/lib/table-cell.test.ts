import { describe, expect, it } from 'vitest'

import {
  cellText,
  headerClass,
  isTotalRow,
  numericClass,
  totalClass,
  totalLabel,
} from './table-cell'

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

describe('isTotalRow', () => {
  it('recognises a row that adds the table up', () => {
    expect(isTotalRow([{ text: 'Итого:' }, { text: '482' }])).toBe(true)
    expect(isTotalRow([{ text: 'Всего' }, { text: '1 000' }])).toBe(true)
    expect(isTotalRow([{ text: 'Итого по разделу 3' }, { text: '482' }])).toBe(true)
  })

  it('leaves a row alone that only mentions the word', () => {
    expect(isTotalRow([{ text: 'Итого не совпало' }])).toBe(false)
    expect(isTotalRow([{ text: 'Сыр' }, { text: '228' }])).toBe(false)
  })
})

describe('totalClass', () => {
  it('separates the total from the records and still aligns its number', () => {
    const total = totalClass('px-3', '482')
    expect(total).toContain('border-t-2')
    expect(total).toContain('font-medium')
    expect(total).toContain('text-right')
    // The label of a total is not a number and keeps the left edge.
    expect(totalClass('px-3', 'Итого:')).not.toContain('text-right')
  })
})

describe('headerClass', () => {
  it('reads a heading in the table voice, not as a 12px uppercase kicker', () => {
    const heading = headerClass()
    expect(heading).toContain('font-sans')
    expect(heading).toContain('font-medium')
    expect(heading).not.toContain('rule-label')
    expect(heading).not.toContain('uppercase')
  })

  it('puts a numeric heading over its own digits', () => {
    // The heading of a column of numbers used to stand at the left edge while the numbers
    // stood at the right: the eye crossed half the column to pair them.
    expect(headerClass(true)).toContain('text-right')
    expect(headerClass()).not.toContain('text-right')
  })
})

describe('totalLabel', () => {
  it('finds the word a document printed somewhere in the row', () => {
    expect(totalLabel([{ text: '' }, { text: '' }, { text: 'Итого:' }, { text: '482' }])).toBe(
      'Итого:',
    )
    expect(totalLabel([{ text: 'Сыр' }, { text: '228' }])).toBe('')
  })
})
