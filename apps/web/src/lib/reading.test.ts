import { describe, expect, it } from 'vitest'

import type { PageReading } from '@/api/types'

import {
  readingCountsLabel,
  readingNote,
  readingSummary,
  readingWords,
  rereadPageLabel,
  rereadPageTitle,
} from './reading'

const page = (index: number, route: PageReading['route'], reasons: string[] = []): PageReading => ({
  index,
  route,
  reasons,
})

describe('how a page was read', () => {
  it('names the path, never an engine', () => {
    expect(readingWords(page(0, 'digital'))).toBe('текст из файла')
    expect(readingWords(page(0, 'fast'))).toBe('быстрое чтение')
    expect(readingWords(page(0, 'vlm'))).toBe('точное чтение')
  })

  it('says why the quick reading was not enough', () => {
    expect(readingNote(page(0, 'vlm', ['complex_layout', 'low_confidence']))).toBe(
      'Страница прочитана точной моделью: на странице таблица или колонки, быстрое чтение было неуверенным.',
    )
  })

  it('says one reason once, and skips a code it does not know', () => {
    expect(readingNote(page(0, 'vlm', ['low_confidence', 'low_confidence_tail', 'new_code']))).toBe(
      'Страница прочитана точной моделью: быстрое чтение было неуверенным.',
    )
    expect(readingNote(page(0, 'vlm', ['new_code']))).toBe('Страница прочитана точной моделью.')
  })

  it('says when a person asked for the thorough reading', () => {
    expect(readingNote(page(0, 'vlm', ['requested']))).toBe(
      'Страница прочитана точной моделью по запросу.',
    )
  })

  it('counts a document by path, in a fixed order, without empty buckets', () => {
    const readings = [page(0, 'vlm'), page(1, 'digital'), page(2, 'fast'), page(3, 'fast')]
    expect(readingSummary(readings)).toBe('из файла 1 · быстро 2 · точно 1')
    expect(readingSummary([page(0, 'fast'), page(1, 'fast')])).toBe('быстро 2')
  })

  it('gives a one-page document its page, and says nothing when nothing was reported', () => {
    expect(readingSummary([page(0, 'vlm')])).toBe('точное чтение')
    expect(readingSummary([])).toBe('')
  })

  it('reads the same line from the three numbers of a job report', () => {
    expect(readingCountsLabel({ digital: 6, fast: 150, vlm: 12 })).toBe(
      'из файла 6 · быстро 150 · точно 12',
    )
    expect(readingCountsLabel({ digital: 0, fast: 1, vlm: 0 })).toBe('быстрое чтение')
    // A pipeline that reads one way only reports nothing, and nothing is printed.
    expect(readingCountsLabel({ digital: 0, fast: 0, vlm: 0 })).toBe('')
    expect(readingCountsLabel(undefined)).toBe('')
  })

  it('calls the page re-read by what it will do', () => {
    expect(rereadPageLabel(true)).toBe('Прочитать точно')
    expect(rereadPageLabel(false)).toBe('Распознать заново')
    expect(rereadPageTitle(true)).toContain('точной моделью')
    expect(rereadPageTitle(false)).toContain('OCR')
  })
})
