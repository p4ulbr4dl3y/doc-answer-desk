import { describe, expect, it } from 'vitest'

import {
  captionOf,
  fragmentNote,
  cellText,
  headerClass,
  isTotalRow,
  numericClass,
  totalClass,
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
    expect(cellText('Номенклатура', false)).toContain('max-md:whitespace-pre')
    expect(cellText('длинное описание позиции в договоре аренды', false)).not.toContain(
      'max-md:whitespace-pre',
    )
    expect(cellText('любая', false)).toContain('break-words')
    // Table cells wrap between words instead of breaking Russian headers into syllables.
    expect(cellText('Номенклатура', false)).not.toContain('hyphens-auto')
  })

  it('holds every cell of a hugging column on one line, at any width', () => {
    // The column is measured by the browser only while nothing in it is allowed to wrap.
    expect(cellText('Номенклатура', true)).toBe('whitespace-nowrap')
    expect(cellText('длинное описание позиции', true)).not.toContain('pre-line')
  })
})

describe('headerClass', () => {
  it('speaks in the table voice, over its own digits', () => {
    // A heading is a column's label, not a kicker over a section: it is not `.rule-label`.
    expect(headerClass()).not.toContain('rule-label')
    expect(headerClass()).toContain('font-sans')
    expect(headerClass(true)).toContain('text-right')
    expect(headerClass(false)).not.toContain('text-right')
  })
})

describe('isTotalRow', () => {
  it('knows the word a document prints at the end of its own sums', () => {
    expect(isTotalRow([{ text: '' }, { text: 'Итого:' }, { text: '482' }])).toBe(true)
    expect(isTotalRow([{ text: 'Всего' }])).toBe(true)
    expect(isTotalRow([{ text: 'Итого по разделу 3' }])).toBe(true)
    // "Итого" beginning a remark is a remark: styling it as a sum says the table adds up
    // where it does not.
    expect(isTotalRow([{ text: 'Итого не совпало' }])).toBe(false)
    expect(isTotalRow([{ text: 'Итого в договоре' }])).toBe(false)
    expect(isTotalRow([{ text: 'Аренда' }, { text: '120 000' }])).toBe(false)
  })
})

describe('totalClass', () => {
  it('separates the sum from what it adds up, and still aligns it by value', () => {
    const sum = totalClass('px-3', '482')
    expect(sum).toContain('border-t-2')
    expect(sum).toContain('font-medium')
    expect(sum).toContain('text-right')
  })
})

describe('captionOf', () => {
  it('names the table by the headings a reader can see', () => {
    expect(captionOf({ cells: [{ text: ' Продукт ' }, { text: 'Итого' }] }, [])).toBe(
      'Продукт, Итого',
    )
  })

  it('falls back to the first row, then says it has no headings', () => {
    expect(captionOf(undefined, [{ cells: [{ text: 'A' }] }])).toBe('A')
    expect(captionOf(undefined, [])).toBe('без заголовков')
  })
})

describe('fragmentNote', () => {
  it('names the row the window starts at', () => {
    // A reader counts from one: `index: 5` is the sixth row of the table.
    expect(fragmentNote({ index: 5, total: 12, headed: true })).toBe('строка 6 из 12')
  })

  it('says nothing when the window starts at the beginning', () => {
    // `строка 1 из 12` under a table shown whole, heading included, would be noise.
    expect(fragmentNote({ index: 0, total: 12, headed: true })).toBe('')
  })

  it('tells a sighted reader the table has no heading', () => {
    // `aria-label` already carried these words, but not everyone reads with a screen reader.
    expect(fragmentNote({ index: 0, total: 12, headed: false })).toBe('без заголовков')
  })

  it('joins both parts with one separator', () => {
    expect(fragmentNote({ index: 2, total: 9, headed: false })).toBe(
      'строка 3 из 9 · без заголовков',
    )
  })

  it('does not invent `из N` when the table length is unknown', () => {
    // The server may not know how long the table is; `строка 6 из undefined` would be a lie.
    expect(fragmentNote({ index: 5, headed: true })).toBe('строка 6')
    expect(fragmentNote({ index: 5, total: 0, headed: true })).toBe('строка 6')
  })
})
