// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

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

/** Two days apart, both safely in the past relative to any clock the test runs on. */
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

function list(props: Partial<Parameters<typeof RecentDialogs>[0]> = {}) {
  const onMore = vi.fn()
  render(
    <RecentDialogs
      rows={ROWS}
      hasNextPage={false}
      isFetchingNextPage={false}
      onMore={onMore}
      {...props}
    />,
  )
  return { onMore }
}

describe('RecentDialogs', () => {
  it('names each day once and leaves the time in the rows', () => {
    list()

    // The day is a heading, so the same date is not printed on every row.
    expect(screen.getAllByRole('heading', { level: 3 })).toHaveLength(2)
    expect(screen.queryByText(/2026/)).not.toBeInTheDocument()
    expect(screen.getByText('09:12')).toBeInTheDocument()
    expect(screen.getByText('11:30')).toBeInTheDocument()
  })

  it('keeps a dialogue with an unreadable date and says so', () => {
    list({ rows: [session('s4', 'Без времени', 'не дата')] })

    expect(screen.getByText('Без даты')).toBeInTheDocument()
    expect(screen.getByText('Без времени')).toBeInTheDocument()
  })

  it('scrolls the list, not the page, once the column is pinned', () => {
    const { container } = render(
      <RecentDialogs
        rows={ROWS}
        hasNextPage={false}
        isFetchingNextPage={false}
        onMore={() => {}}
      />,
    )

    // `lg:max-h` + `lg:overflow-y-auto` on the first child is the whole ceiling.
    expect(container.firstElementChild).toHaveClass('lg:overflow-y-auto')
    expect(container.firstElementChild).toHaveClass('lg:max-h-[calc(100dvh-11rem)]')
  })

  it('offers the next page only while there is one, and always outside the scroll', async () => {
    const onMore = vi.fn()
    const { rerender } = render(
      <RecentDialogs rows={ROWS} hasNextPage isFetchingNextPage={false} onMore={() => {}} />,
    )
    const more = screen.getByRole('button', { name: 'Показать ещё' })
    expect(more.closest('.lg\\:overflow-y-auto')).toBeNull()

    rerender(<RecentDialogs rows={ROWS} hasNextPage isFetchingNextPage onMore={vi.fn()} />)
    expect(screen.getByRole('button', { name: 'Загружаю…' })).toBeDisabled()

    rerender(
      <RecentDialogs rows={ROWS} hasNextPage={false} isFetchingNextPage={false} onMore={onMore} />,
    )
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('asks for the next page when the button is pressed', async () => {
    const onMore = vi.fn()
    list({ hasNextPage: true, onMore })

    await userEvent.click(screen.getByRole('button', { name: 'Показать ещё' }))
    expect(onMore).toHaveBeenCalledOnce()
  })
})
