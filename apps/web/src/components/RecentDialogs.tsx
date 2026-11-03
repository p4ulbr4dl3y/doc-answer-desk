import { Link } from '@tanstack/react-router'
import { useMemo } from 'react'

import type { SessionInfo } from '@/api/types'
import { formatTime } from '@/lib/format'
import { groupByDay } from '@/lib/recent'

import { Button } from './ui'

type Props = {
  rows: readonly SessionInfo[]
  hasNextPage: boolean
  isFetchingNextPage: boolean
  onMore: () => void
}

/**
 * The history of dialogues, grouped by day and capped to the window.
 *
 * A list of twenty rows is 1500px tall: uncapped it dictates the height of the whole
 * screen, turns «недавние» into the archive and makes `sticky` — the reason the column
 * exists — do nothing at all. So the list scrolls, the column does not, and the button that
 * brings the next page stays outside the scroll area where it can always be reached.
 *
 * Rows print the time, not the date: the date is the group's label, once.
 */
export function RecentDialogs({ rows, hasNextPage, isFetchingNextPage, onMore }: Props) {
  const groups = useMemo(() => groupByDay(rows), [rows])

  return (
    <>
      {/* Below `lg` the column is a section of the page, not a pinned rail: nesting a
          scroll area inside the page scroll on a phone traps the thumb. */}
      <div className="lg:max-h-[calc(100dvh-11rem)] lg:overflow-y-auto lg:overscroll-contain">
        {groups.map((group) => (
          <section key={group.key}>
            <h3 className="rule-label sticky top-0 bg-paper pt-2 pb-3 text-ink-faint">
              {group.label}
            </h3>
            <ul className="divide-y divide-rule">
              {group.rows.map((session) => (
                <li key={session.session_id}>
                  <Link
                    to="/chat/$sessionId"
                    params={{ sessionId: session.session_id }}
                    className="group -mx-3 block min-h-14 rounded-control px-3 py-3 transition-colors duration-150 ease-out-quick hover:bg-sheet"
                  >
                    <p className="line-clamp-2 text-small leading-5 text-ink group-hover:underline group-hover:decoration-marker group-hover:decoration-2 group-hover:underline-offset-4">
                      {session.title}
                    </p>
                    <p className="numeric mt-1 font-mono text-caption text-ink-faint">
                      {formatTime(session.started_at)}
                    </p>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      {hasNextPage ? (
        <div className="border-t border-rule pt-3">
          <Button variant="ghost" size="sm" onClick={onMore} disabled={isFetchingNextPage}>
            {isFetchingNextPage ? 'Загружаю…' : 'Показать ещё'}
          </Button>
        </div>
      ) : null}
    </>
  )
}
