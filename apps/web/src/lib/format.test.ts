import { describe, expect, it } from 'vitest'

import {
  chunksLabel,
  documentName,
  formatDate,
  jobStateLabel,
  pageLabel,
  plural,
  shortId,
} from './format'

describe('shortId', () => {
  it('leaves a short id alone', () => {
    expect(shortId('abc', 8)).toBe('abc')
  })

  it('elides a long id', () => {
    expect(shortId('0123456789abcdef', 8)).toBe('01234567…')
  })
})

describe('pageLabel', () => {
  it('shows one-based pages', () => {
    expect(pageLabel(0, 0)).toBe('стр. 1')
  })

  it('shows a range for a chunk that spans pages', () => {
    expect(pageLabel(6, 7)).toBe('стр. 7–8')
  })
})

describe('plural', () => {
  it('picks the Russian form by the last digits', () => {
    expect(plural(1, 'фрагмент', 'фрагмента', 'фрагментов')).toBe('фрагмент')
    expect(plural(3, 'фрагмент', 'фрагмента', 'фрагментов')).toBe('фрагмента')
    expect(plural(11, 'фрагмент', 'фрагмента', 'фрагментов')).toBe('фрагментов')
    expect(plural(21, 'фрагмент', 'фрагмента', 'фрагментов')).toBe('фрагмент')
    expect(plural(112, 'фрагмент', 'фрагмента', 'фрагментов')).toBe('фрагментов')
  })
})

describe('chunksLabel', () => {
  it('counts chunks in words', () => {
    expect(chunksLabel(0)).toBe('0 фрагментов')
    expect(chunksLabel(5)).toBe('5 фрагментов')
    expect(chunksLabel(22)).toBe('22 фрагмента')
  })
})

describe('documentName', () => {
  it('prefers the connector source', () => {
    expect(documentName('docs/report.pdf', 'abc')).toBe('docs/report.pdf')
  })

  it('falls back to a short id when the store has no name', () => {
    expect(documentName('', '0123456789abcdef')).toContain('01234567')
  })
})

describe('formatDate', () => {
  it('passes an unparsable value through', () => {
    expect(formatDate('not-a-date')).toBe('not-a-date')
  })

  it('formats an ISO timestamp', () => {
    expect(formatDate('2026-10-31T12:00:00Z')).not.toBe('')
  })

  it('renders nothing for an empty value', () => {
    expect(formatDate(null)).toBe('')
    expect(formatDate(undefined)).toBe('')
  })
})

describe('jobStateLabel', () => {
  it('translates known states', () => {
    expect(jobStateLabel('queued')).toBe('в очереди')
    expect(jobStateLabel('running')).toBe('идёт')
    expect(jobStateLabel('done')).toBe('готово')
    expect(jobStateLabel('failed')).toBe('ошибка')
  })

  it('passes an unknown state through', () => {
    expect(jobStateLabel('paused')).toBe('paused')
  })
})
