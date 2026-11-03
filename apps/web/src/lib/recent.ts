/**
 * The recent-dialogues list reads as a diary, so it is grouped by day: a column that prints
 * the full date on every row spends its loudest column (mono, tabular digits) on a fact that
 * repeats thirteen times, and hides the only thing that differs — the time.
 */
export type DayGroup<T> = {
  /** Sort key of the group; rows inside a group keep the order the server sent. */
  key: string
  /** «Сегодня», «Вчера», «12 октября», «12 октября 2025». */
  label: string
  rows: T[]
}

const DAY = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long' })
const DAY_WITH_YEAR = new Intl.DateTimeFormat('ru-RU', {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
})
const UNKNOWN = 'Без даты'

function startOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
}

function parse(value: string): Date | null {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

/**
 * The day a row belongs to, in the reader's own timezone. «Сегодня» and «Вчера» are computed
 * against the current day, not against the clock: a dialogue from 23:50 is «Вчера», not 24
 * hours ago.
 */
export function dayLabel(value: string, now: Date = new Date()): string {
  const date = parse(value)
  if (!date) return UNKNOWN
  const day = startOfDay(date)
  const today = startOfDay(now)
  const oneDay = 24 * 60 * 60 * 1000
  if (day === today) return 'Сегодня'
  if (day === today - oneDay) return 'Вчера'
  return date.getFullYear() === now.getFullYear() ? DAY.format(date) : DAY_WITH_YEAR.format(date)
}

/** Newest first in, days out. A row with a date the browser cannot read is not dropped. */
export function groupByDay<T extends { started_at: string }>(
  rows: readonly T[],
  now: Date = new Date(),
): DayGroup<T>[] {
  const groups: DayGroup<T>[] = []
  for (const row of rows) {
    const date = parse(row.started_at)
    const key = date ? `${startOfDay(date)}` : 'unknown'
    const last = groups.at(-1)
    if (last && last.key === key) {
      last.rows.push(row)
      continue
    }
    groups.push({ key, label: dayLabel(row.started_at, now), rows: [row] })
  }
  return groups
}
