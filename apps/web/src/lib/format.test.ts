import { describe, expect, it } from 'vitest'

import {
  chunksLabel,
  documentsLabel,
  formatDate,
  formatTime,
  headingFromText,
  jobStateLabel,
  pageLabel,
  pagesLabel,
  plural,
  shortId,
  sourceInfo,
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

describe('pagesLabel', () => {
  it('counts a single page in words', () => {
    expect(pagesLabel(2, 2)).toBe('3 страницы')
  })

  it('shows a range otherwise', () => {
    expect(pagesLabel(1, 3)).toBe('стр. 2–4')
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

describe('documentsLabel', () => {
  it('counts documents in words', () => {
    expect(documentsLabel(1)).toBe('1 документ')
    expect(documentsLabel(30)).toBe('30 документов')
  })
})

describe('sourceInfo', () => {
  it('turns a connector name into a category and an act number', () => {
    const info = sourceInfo('ecology__mnr-gov-ru__1-26-63c1f480.jsonl', '719d97e3ff26deeb')
    expect(info.title).toBe('Экология · № 1-26')
    expect(info.category).toBe('ecology')
  })

  it('reads a transliterated slug as words', () => {
    const info = sourceInfo('education__spbu-ru__algoritmy-deystviy-bf3273c7.jsonl', 'x')
    expect(info.title).toBe('Образование · Algoritmy deystviy')
  })

  it('decodes a byte-encoded Russian name', () => {
    const source =
      'health__static-0-minzdrav-gov-ru__D0-9A-D0-B0-D0-B4-D1-80-D0-BE-D0-B2-D0-B-2bbc1a2a.jsonl'
    expect(sourceInfo(source, 'x').title).toBe('Здравоохранение · Кадров…')
  })

  it('does not read an act number as byte-encoded text', () => {
    expect(sourceInfo('ecology__mnr-gov-ru__12-20-a7c5f6a2.jsonl', 'x').title).toBe(
      'Экология · № 12-20',
    )
  })

  it('keeps a human file name when the connector gives no structure', () => {
    expect(sourceInfo('акт проверки.pdf', 'abc').title).toBe('Акт проверки')
  })

  it('falls back to the host when the slug is only encoded spaces', () => {
    const source =
      'procurement__www-mosvodokanal-ru__20-20-20-20-20-20-20-20-20-20-201-20-202-e5400a94.jsonl'
    expect(sourceInfo(source, 'x').title).toBe('Закупки · mosvodokanal.ru')
  })

  it('falls back to the id when there is no name at all', () => {
    expect(sourceInfo('', '0123456789abcdef').title).toContain('01234567')
  })
})

describe('headingFromText', () => {
  it('takes the first readable line of an act', () => {
    expect(headingFromText('УТВЕРЖДАЮ:\nДиректор\n\nАкт обследования № 1/26\nещё')).toBe(
      'Акт обследования № 1/26',
    )
  })

  it('ignores a line made of digits and markup', () => {
    expect(headingFromText('<table><tr><td>1</td></tr></table>\nПриказ № 912')).toBe('Приказ № 912')
  })

  it('does not mistake the approval block for a title', () => {
    const text =
      'УТВЕРЖДАЮ:\nДиректор Департамента\nгосударственной политики и регулирования\n\nАкт обследования № 1/26'
    expect(headingFromText(text)).toBe('Акт обследования № 1/26')
  })

  it('returns nothing for empty text', () => {
    expect(headingFromText('')).toBeNull()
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

describe('formatTime', () => {
  it('renders a clock time', () => {
    expect(formatTime('2026-10-31T12:00:00Z')).toMatch(/\d{1,2}:\d{2}/)
  })

  it('renders nothing for a bad value', () => {
    expect(formatTime('nope')).toBe('')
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
