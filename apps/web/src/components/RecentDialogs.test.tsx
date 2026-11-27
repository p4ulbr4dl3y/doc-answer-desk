// @vitest-environment jsdom
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { SessionInfo } from '@/api/types'

import { RecentDialogs } from './RecentDialogs'

vi.mock('@tanstack/react-router', () => ({
  Link: ({
    to,
    params,
    children,
    ...rest
  }: {
    to: string
    params?: Record<string, string>
    children: React.ReactNode
  }) => (
    <a href={`${to}/${params?.sessionId ?? ''}`} {...rest}>
      {children}
    </a>
  ),
}))

/** The hook is the seam: the rail owns its query, the server owns the history. */
const history = vi.hoisted(() => ({
  q: '',
  data: null as null | { pages: { sessions: unknown[]; next_before: string | null }[] },
  isPending: false,
  isError: false,
  hasNextPage: false,
  isFetchingNextPage: false,
  fetchNextPage: () => undefined,
  refetch: () => undefined,
  error: null as unknown,
}))
vi.mock('@/api/queries', () => ({
  useSessions: (_limit: number, options: { q?: string } = {}) => {
    history.q = options.q ?? ''
    return history
  },
}))

function session(id: string, title: string, startedAt: string): SessionInfo {
  return {
    session_id: id,
    title,
    started_at: startedAt,
    namespace: 'ns',
    pipeline_hash: 'hash',
    model: 'fake',
  } as SessionInfo
}

const ROWS = [
  session('s1', 'Кто подписал приказ', '2026-11-03T09:12:00+03:00'),
  session('s2', 'Сроки оплаты', '2026-11-03T08:00:00+03:00'),
  session('s3', 'Налоги', '2026-10-20T11:30:00+03:00'),
]

function withRows(rows: unknown[] = ROWS) {
  history.data = { pages: [{ sessions: rows, next_before: null }] }
  history.isPending = false
  history.isError = false
}

beforeEach(() => {
  // The rows are fixed dates, so the clock is fixed too. Day headings are computed from
  // "now", and a suite that ran at 23:59 read «Сегодня» where the same rows read «Вчера»
  // at 00:01: the test passed all day and failed after midnight.
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-03T12:00:00+03:00'))
  history.q = ''
  history.isPending = false
  history.isError = false
  history.hasNextPage = false
  history.isFetchingNextPage = false
  history.fetchNextPage = vi.fn()
  history.refetch = vi.fn()
  history.error = null
  withRows()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('RecentDialogs', () => {
  it('names each day once and leaves the time in the rows', () => {
    render(<RecentDialogs />)

    // Two rows share a day, so the date is a heading and the rows print only the time.
    expect(screen.getAllByRole('heading', { level: 3 })).toHaveLength(1)
    expect(screen.queryByText(/2026/)).not.toBeInTheDocument()
    const localTime = (value: string) =>
      new Intl.DateTimeFormat('ru-RU', { timeStyle: 'short' }).format(new Date(value))
    expect(screen.getByText(localTime(ROWS[0]?.started_at ?? ''))).toBeInTheDocument()
    // The lone row carries its own date: there is no heading above a single row.
    expect(
      screen.getByText(`20 октября · ${localTime(ROWS[2]?.started_at ?? '')}`),
    ).toBeInTheDocument()
  })

  it('keeps a dialogue with an unreadable date and says so', () => {
    withRows([session('s4', 'Без времени', 'не дата')])
    render(<RecentDialogs />)

    // One row, so the date travels in the row instead of standing over it.
    expect(screen.getByText('Без даты')).toBeInTheDocument()
    expect(screen.getByText('Без времени')).toBeInTheDocument()
  })

  it('bounds the whole rail, so the list is the only thing that scrolls', () => {
    const { container } = render(<RecentDialogs />)

    // The ceiling belongs to the rail — heading, search, list and pager — not to the list:
    // a ceiling on the list alone let the page grow by whatever sat around it.
    expect(container.firstElementChild).toHaveClass('lg:max-h-[calc(100dvh-10rem)]')
    expect(container.querySelector('.lg\\:overflow-y-auto')).toHaveClass('lg:flex-1')
  })

  it('hides the field until it is asked for, then searches the whole history', async () => {
    render(<RecentDialogs />)

    const toggle = screen.getByRole('button', { name: 'Найти диалог' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument()

    await userEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const field = screen.getByRole('searchbox', { name: 'Найти диалог' })
    expect(field).toHaveFocus()

    await userEvent.type(field, 'приказ')
    // The question leaves the component: a page of rows cannot answer for a history.
    await waitFor(() => expect(history.q).toBe('приказ'))
  })

  it('marks the words that brought the row here', async () => {
    render(<RecentDialogs />)

    await userEvent.click(screen.getByRole('button', { name: 'Найти диалог' }))
    await userEvent.type(screen.getByRole('searchbox', { name: 'Найти диалог' }), 'оплаты')

    // A filtered row with no mark leaves the reader to guess why it survived the filter.
    const marks = await screen.findAllByText('оплаты', { selector: 'mark' })
    expect(marks).toHaveLength(1)
    expect(marks[0]).toHaveClass('highlight')
  })

  it('takes the field away and forgets the question on Escape', async () => {
    render(<RecentDialogs />)

    await userEvent.click(screen.getByRole('button', { name: 'Найти диалог' }))
    await userEvent.type(screen.getByRole('searchbox', { name: 'Найти диалог' }), 'налог')
    await userEvent.keyboard('{Escape}')

    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Найти диалог' })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
    await waitFor(() => expect(history.q).toBe(''))
  })

  it('says the search found nothing only where nothing was searched for', async () => {
    history.data = { pages: [{ sessions: [], next_before: null }] }
    const { rerender } = render(<RecentDialogs />)

    // No query: the history is empty, and the empty state is about the history.
    expect(screen.getByText('Пока ни одного диалога. Первый вопрос появится здесь.')).toBeVisible()

    await userEvent.click(screen.getByRole('button', { name: 'Найти диалог' }))
    await userEvent.type(screen.getByRole('searchbox', { name: 'Найти диалог' }), 'газпром')
    rerender(<RecentDialogs />)

    // With a query the same emptiness means something else, and says so.
    await waitFor(() =>
      expect(screen.getByText('Среди всех диалогов ничего не нашлось.')).toBeVisible(),
    )
  })

  it('offers the next page outside the scroll, only while there is one', async () => {
    history.hasNextPage = true
    const { rerender } = render(<RecentDialogs />)

    const more = screen.getByRole('button', { name: 'Показать ещё' })
    expect(more.closest('.lg\\:overflow-y-auto')).toBeNull()
    // The rule above the pager is what separates it from the list's last row; a caption
    // counting the loaded rows would be the same fact said twice.
    expect(screen.queryByText(/Показаны последние/)).not.toBeInTheDocument()

    await userEvent.click(more)
    expect(history.fetchNextPage).toHaveBeenCalledOnce()

    history.hasNextPage = false
    rerender(<RecentDialogs />)
    expect(screen.queryByRole('button', { name: 'Показать ещё' })).not.toBeInTheDocument()
  })

  it('shows a page of rows as a few days, not as a wall of twenty', () => {
    render(<RecentDialogs />)

    // Only the day that holds more than one row earns a heading.
    const groups = screen.getAllByRole('heading', { level: 3 })
    expect(groups.map((group) => group.textContent)).toEqual(['Сегодня'])
    expect(screen.getAllByRole('listitem')).toHaveLength(3)
    const today = groups[0]?.parentElement
    expect(today).toBeTruthy()
    expect(within(today as HTMLElement).getAllByRole('listitem')).toHaveLength(2)
  })
})
