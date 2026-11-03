import { describe, expect, it } from 'vitest'

import { dayLabel, groupByDay } from './recent'

// A fixed afternoon, so «Сегодня» and «Вчера» mean something stable in the test.
const NOW = new Date('2026-11-03T15:00:00+03:00')

function row(id: string, at: string) {
  return { session_id: id, started_at: at, title: id }
}

describe('dayLabel', () => {
  it('names the current day and the one before it in words', () => {
    expect(dayLabel('2026-11-03T09:12:00+03:00', NOW)).toBe('Сегодня')
    expect(dayLabel('2026-11-02T23:50:00+03:00', NOW)).toBe('Вчера')
  })

  it('counts days by the calendar, not by hours before now', () => {
    // 21 hours ago, but two calendar days back: «Вчера» would be a lie.
    expect(dayLabel('2026-11-01T18:00:00+03:00', NOW)).toBe('1 ноября')
    // 30 hours ago and still «Вчера»: the clock is not how a reader counts.
    expect(dayLabel('2026-11-02T09:00:00+03:00', NOW)).toBe('Вчера')
  })

  it('adds the year only when it is not this year', () => {
    expect(dayLabel('2026-03-14T12:00:00+03:00', NOW)).toBe('14 марта')
    expect(dayLabel('2025-03-14T12:00:00+03:00', NOW)).toBe('14 марта 2025 г.')
  })

  it('keeps a row with an unreadable date instead of dropping it', () => {
    expect(dayLabel('не дата', NOW)).toBe('Без даты')
    expect(dayLabel('', NOW)).toBe('Без даты')
  })
})

describe('groupByDay', () => {
  it('collects neighbours of the same day and keeps the order the server sent', () => {
    const groups = groupByDay(
      [
        row('a', '2026-11-03T14:00:00+03:00'),
        row('b', '2026-11-03T09:00:00+03:00'),
        row('c', '2026-11-02T22:00:00+03:00'),
        row('d', '2026-10-30T10:00:00+03:00'),
      ],
      NOW,
    )

    expect(groups.map((group) => group.label)).toEqual(['Сегодня', 'Вчера', '30 октября'])
    expect(groups.map((group) => group.rows.map((item) => item.session_id))).toEqual([
      ['a', 'b'],
      ['c'],
      ['d'],
    ])
  })

  it('does not merge two rows of the same day that arrive apart', () => {
    // Groups follow the list, so a page boundary cannot reorder anything; a repeated day
    // would mean the server broke its own sort, and merging would hide that.
    const groups = groupByDay(
      [row('a', '2026-11-03T14:00:00+03:00'), row('b', '2026-11-01T14:00:00+03:00')],
      NOW,
    )

    expect(groups).toHaveLength(2)
  })

  it('returns nothing for an empty history', () => {
    expect(groupByDay([], NOW)).toEqual([])
  })
})
