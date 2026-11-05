import { Link } from '@tanstack/react-router'
import { useDeferredValue, useMemo, useRef, useState } from 'react'

import { useSessions } from '@/api/queries'
import type { SessionInfo } from '@/api/types'
import { highlight } from '@/lib/document'
import { formatTime } from '@/lib/format'
import { groupByDay } from '@/lib/recent'
import { useMoreBelow } from '@/hooks/useMoreBelow'

import { Button, ErrorNotice, Skeleton } from './ui'

/**
 * One dialogue: its name, and the smallest true answer to "when". While the rail is
 * searching, the row also says why it is here: the words that were asked for are marked in
 * the name they were found in. A filtered list whose rows show no mark leaves the reader to
 * guess, and the guess is usually "the search is broken".
 */
function Row({ session, meta, query }: { session: SessionInfo; meta: string; query: string }) {
  return (
    <li>
      <Link
        to="/chat/$sessionId"
        params={{ sessionId: session.session_id }}
        /* Two lines cut a long question; the whole of it stays one hover away. */
        title={session.title}
        className="group block min-h-14 rounded-control px-4 py-3 transition-colors duration-150 ease-out-quick can-hover:bg-sheet"
      >
        <p
          className="line-clamp-2 text-small leading-5 text-ink hoverable:group-hover:underline hoverable:group-hover:decoration-marker hoverable:group-hover:decoration-2 hoverable:group-hover:underline-offset-4"
          title={session.title}
        >
          {query
            ? highlight(session.title, query).map((segment, index) =>
                segment.hit ? (
                  <mark key={index} className="highlight text-ink">
                    {segment.text}
                  </mark>
                ) : (
                  <span key={index}>{segment.text}</span>
                ),
              )
            : session.title}
        </p>
        <p className="numeric mt-1 font-mono text-caption text-ink-faint">{meta}</p>
      </Link>
    </li>
  )
}

/**
 * The history of dialogues: a rail that scrolls inside itself, grouped by day, searchable
 * on demand.
 *
 * A list of twenty rows is 1500px tall: uncapped it dictates the height of the whole
 * screen, turns «недавние» into the archive and makes `sticky` — the reason the column
 * exists — do nothing at all. So the list scrolls, the column does not, and the button that
 * brings the next page stays outside the scroll area where it can always be reached.
 *
 * Rows print the time, not the date: the date is the group's label, once.
 *
 * The field is summoned, not parked: a rail that always carries an input spends its first
 * line on a control most visits do not use. The question goes to the server, which filters
 * the whole history before the cursor — twenty local rows cannot answer for a hundred.
 */
export function RecentDialogs() {
  const [searchOpen, setSearchOpen] = useState(false)
  const [query, setQuery] = useState('')
  // The list stays on screen while the answer for the next keystroke travels.
  const needle = useDeferredValue(query.trim())
  const sessions = useSessions(20, { q: needle })
  const rows = useMemo(
    () => sessions.data?.pages.flatMap((page) => page.sessions) ?? [],
    [sessions.data],
  )
  const groups = useMemo(() => groupByDay(rows), [rows])
  // The list is cut by its ceiling, and a cut that does not say so reads as the end of the
  // history. The mask is surface-agnostic and takes no room, so it can appear and go.
  const listRef = useRef<HTMLDivElement>(null)
  const more = useMoreBelow(listRef, `${rows.length}:${needle}`)

  return (
    // The rail is one bounded column: heading, search, list and pager share a ceiling, and
    // the list is the only part that scrolls. A ceiling on the list alone meant the page
    // grew by whatever sat around it — 31px of scrollbar under a screen that fits.
    <div className="lg:flex lg:max-h-[calc(100dvh-10rem)] lg:flex-col">
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-rule pb-2">
        <h2 className="rule-label">Недавние диалоги</h2>
        <Button
          variant="ghost"
          size="sm"
          aria-expanded={searchOpen}
          aria-label="Найти диалог"
          onClick={() => {
            setSearchOpen((open) => !open)
            if (searchOpen) setQuery('')
          }}
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            className="size-4"
            aria-hidden="true"
          >
            <circle cx="11" cy="11" r="6.5" />
            <path d="m16 16 4.5 4.5" />
          </svg>
        </Button>
      </div>
      {searchOpen ? (
        <label className="block shrink-0 py-2">
          <span className="sr-only">Найти диалог</span>
          <input
            autoFocus
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                setSearchOpen(false)
                setQuery('')
              }
            }}
            placeholder="Название или вопрос"
            className="field"
          />
        </label>
      ) : null}
      {sessions.isPending ? <Skeleton rows={3} className="py-3" /> : null}
      {sessions.isError ? (
        <div className="py-4">
          <ErrorNotice
            error={sessions.error}
            title="История не загрузилась"
            onRetry={() => void sessions.refetch()}
          />
        </div>
      ) : null}
      {sessions.data ? (
        rows.length === 0 ? (
          /* A heading over nothing is indistinguishable from a load that failed. The
             empty state states the fact and the next step in the length of one row. */
          <p className="py-3 text-small leading-5 text-ink-faint">
            {needle
              ? 'Среди всех диалогов ничего не нашлось.'
              : 'Пока ни одного диалога. Первый вопрос появится здесь.'}
          </p>
        ) : (
          <>
            {/* Below `lg` the column is a section of the page, not a pinned rail: nesting a
                scroll area inside the page scroll on a phone traps the thumb. */}
            <div
              ref={listRef}
              className={`lg:min-h-0 lg:flex-1 lg:overflow-y-auto lg:overscroll-contain ${
                more ? 'scroll-shade' : ''
              }`}
            >
              {groups.map((group) =>
                /* A heading over a single row is a heading over nothing: it costs a line to
                   say what the row could say itself. One dialogue in a day is a fact about
                   the row, so the date moves into it. */
                group.rows.length > 1 ? (
                  <section key={group.key}>
                    <h3 className="rule-label sticky top-0 bg-paper pt-2 pb-2 text-ink-faint">
                      {group.label}
                    </h3>
                    <ul className="divide-y divide-rule">
                      {group.rows.map((session) => (
                        <Row
                          key={session.session_id}
                          session={session}
                          query={needle}
                          meta={formatTime(session.started_at)}
                        />
                      ))}
                    </ul>
                  </section>
                ) : (
                  <ul key={group.key} className="divide-y divide-rule">
                    {group.rows.map((session) => (
                      <Row
                        key={session.session_id}
                        session={session}
                        /* A row with no readable time is a date and nothing else — no
                           dangling separator. */
                        query={needle}
                        meta={[group.label, formatTime(session.started_at)]
                          .filter(Boolean)
                          .join(' · ')}
                      />
                    ))}
                  </ul>
                ),
              )}
            </div>
            {sessions.hasNextPage ? (
              <div className="shrink-0 border-t border-rule pt-3">
                {/* The pager sits outside the scroll, so it is visible before the reader
                    reaches the list's end. The rule above it is what says it is not the
                    list's last row; a caption counting the loaded rows said it a second
                    time, in a number the reader has no use for. */}
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => void sessions.fetchNextPage()}
                  disabled={sessions.isFetchingNextPage}
                >
                  {sessions.isFetchingNextPage ? 'Загружаю…' : 'Показать ещё'}
                </Button>
              </div>
            ) : null}
          </>
        )
      ) : null}
    </div>
  )
}
