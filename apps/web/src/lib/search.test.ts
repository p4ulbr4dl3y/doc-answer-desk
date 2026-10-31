import { describe, expect, it } from 'vitest'

import {
  CORPUS_PAGE_SIZE,
  MAX_PAGE_SIZE,
  corpusSearch,
  cursorValue,
  documentSearch,
  intValue,
  limitValue,
  queueSearch,
} from './search'

describe('cursorValue', () => {
  it('trims a non-empty string', () => {
    expect(cursorValue('  doc-2 ')).toBe('doc-2')
  })

  it('rejects everything that is not a cursor', () => {
    expect(cursorValue(undefined)).toBeUndefined()
    expect(cursorValue('')).toBeUndefined()
    expect(cursorValue('   ')).toBeUndefined()
    expect(cursorValue(42)).toBeUndefined()
  })

  it('takes the first value of a repeated param', () => {
    expect(cursorValue(['a', 'b'])).toBe('a')
  })
})

describe('intValue', () => {
  it('parses digits and numeric strings', () => {
    expect(intValue('7')).toBe(7)
    expect(intValue(7)).toBe(7)
  })

  it('rejects garbage instead of returning NaN', () => {
    expect(intValue('7.5')).toBeUndefined()
    expect(intValue('-1')).toBeUndefined()
    expect(intValue('abc')).toBeUndefined()
    expect(intValue('')).toBeUndefined()
    expect(intValue(null)).toBeUndefined()
  })

  it('respects an explicit range', () => {
    expect(intValue('0', { min: 1, max: 10 })).toBeUndefined()
    expect(intValue('11', { min: 1, max: 10 })).toBeUndefined()
    expect(intValue('10', { min: 1, max: 10 })).toBe(10)
  })
})

describe('limitValue', () => {
  it('falls back to the page size for missing or out-of-range values', () => {
    expect(limitValue(undefined)).toBe(CORPUS_PAGE_SIZE)
    expect(limitValue('0')).toBe(CORPUS_PAGE_SIZE)
    expect(limitValue(String(MAX_PAGE_SIZE + 1))).toBe(CORPUS_PAGE_SIZE)
  })

  it('keeps a valid page size', () => {
    expect(limitValue('200')).toBe(200)
  })
})

describe('corpusSearch', () => {
  it('returns only the limit when there is no cursor', () => {
    expect(corpusSearch({})).toEqual({ limit: CORPUS_PAGE_SIZE })
  })

  it('keeps a cursor and a limit', () => {
    expect(corpusSearch({ after: 'doc-9', limit: '25' })).toEqual({ after: 'doc-9', limit: 25 })
  })

  it('drops an empty cursor so the URL stays canonical', () => {
    expect(corpusSearch({ after: '', limit: '25' })).toEqual({ limit: 25 })
  })
})

describe('documentSearch', () => {
  it('has no window when both bounds are absent', () => {
    expect(documentSearch({})).toEqual({})
  })

  it('reads a two-sided window', () => {
    expect(documentSearch({ page_from: '2', page_to: '5' })).toEqual({ page_from: 2, page_to: 5 })
  })

  it('collapses a single bound to one page', () => {
    expect(documentSearch({ page_from: '3' })).toEqual({ page_from: 3, page_to: 3 })
    expect(documentSearch({ page_to: '3' })).toEqual({ page_from: 3, page_to: 3 })
  })

  it('swaps reversed bounds', () => {
    expect(documentSearch({ page_from: '5', page_to: '2' })).toEqual({ page_from: 2, page_to: 5 })
  })

  it('ignores a broken bound instead of producing a partial window', () => {
    expect(documentSearch({ page_from: 'abc', page_to: '4' })).toEqual({
      page_from: 4,
      page_to: 4,
    })
  })

  it('keeps the highlighted chunk', () => {
    expect(documentSearch({ page_from: '1', chunk: 'c-1' })).toEqual({
      page_from: 1,
      page_to: 1,
      chunk: 'c-1',
    })
  })
})

describe('queueSearch', () => {
  it('keeps a job id', () => {
    expect(queueSearch({ job: 'abc123' })).toEqual({ job: 'abc123' })
  })

  it('is empty without one', () => {
    expect(queueSearch({})).toEqual({})
  })
})
