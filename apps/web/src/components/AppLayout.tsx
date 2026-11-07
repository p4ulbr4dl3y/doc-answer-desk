import { Link, Outlet, useMatchRoute, useRouterState } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'

import { useJobs, useMe } from '@/api/queries'
import { isUnauthorized } from '@/lib/errors'
import { startSessionMonitor } from '@/lib/session'
import { getToken, subscribeToken } from '@/lib/token'
import { chord } from '@/lib/keys'
import { openPalette } from '@/lib/palette'
import { CORPUS_PAGE_SIZE } from '@/lib/search'

import { CommandPalette } from './CommandPalette'
import { AccountMenu, AccountTab } from './AccountMenu'
import { TokenScreen } from './TokenScreen'
import { Kbd } from './Kbd'
import { ErrorNotice, Spinner } from './ui'

/** The active tab is underlined at the header's own rule, so the nav reads as a tab set. */
function navClass(isActive: boolean): string {
  const base =
    'flex h-14 items-center px-3 text-small transition-colors duration-150 ease-out-quick'
  return isActive
    ? `${base} tab-current font-medium text-ink`
    : `${base} text-ink-soft can-hover:text-ink`
}

function tabClass(isActive: boolean): string {
  const base =
    'flex min-h-14 flex-1 flex-col items-center justify-center gap-0.5 text-caption font-medium transition-colors duration-150 ease-out-quick'
  return isActive ? `${base} tab-current-up text-ink` : `${base} text-ink-faint can-hover:text-ink`
}

function IconChat() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      className="size-5"
      aria-hidden="true"
    >
      <path d="M4 5.5h16v11H9l-5 3.5z" strokeLinejoin="round" />
    </svg>
  )
}

function IconSearch() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      className="size-5"
      aria-hidden="true"
    >
      <circle cx="10.5" cy="10.5" r="6" />
      <path d="m15 15 4.5 4.5" strokeLinecap="round" />
    </svg>
  )
}

function IconDocs() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      className="size-5"
      aria-hidden="true"
    >
      <path d="M7 3.5h7l4 4v13H7z" strokeLinejoin="round" />
      <path d="M10 12h5M10 16h5" strokeLinecap="round" />
    </svg>
  )
}

function IconUpload() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      className="size-5"
      aria-hidden="true"
    >
      <path d="M12 15V4m0 0L8 8m4-4 4 4" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M4 15v4.5h16V15" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

export function AppLayout() {
  const me = useMe()
  useEffect(() => {
    let hadToken = Boolean(getToken())
    const unsubscribe = subscribeToken(() => {
      const hasToken = Boolean(getToken())
      if (hadToken && !hasToken) {
        // Drop cached data and close every active stream after a 401/revocation.
        window.location.reload()
      }
      hadToken = hasToken
    })
    const stopMonitor = startSessionMonitor()
    return () => {
      unsubscribe()
      stopMonitor()
    }
  }, [])
  const matchRoute = useMatchRoute()
  const jobs = useJobs(Boolean(me.data))
  const running = (jobs.data?.jobs ?? []).filter(
    (job) => job.state === 'queued' || job.state === 'running',
  )
  // A fraction is a fact only when every running job has a total the server confirmed. A
  // job with `total: null` used to contribute `processed` to both sides, so a running job
  // read "5 из 5" at 100% — a number nobody sent. Otherwise the strip says that work is
  // happening and nothing more.
  const counted = running.length > 0 && running.every((job) => job.total !== null)
  const processed = counted
    ? running.reduce((sum, job) => sum + Math.min(job.processed, job.total ?? 0), 0)
    : 0
  const total = counted ? running.reduce((sum, job) => sum + (job.total ?? 0), 0) : 0
  const fraction = counted && total > 0

  // A section owns everything under its path. Matching the route exactly left the tab bar
  // with no current tab the moment the reader opened anything: a document page is still
  // «Документы», a conversation is still «Чат», and a nav that answers "where am I?" with
  // silence is the one thing a tab set exists to avoid.
  const pathname = useRouterState({ select: (state) => state.location.pathname })
  const chat = pathname === '/' || pathname.startsWith('/chat/')
  const search = pathname === '/search'
  const corpus = pathname === '/corpus' || pathname.startsWith('/corpus/')
  const queue = pathname === '/queue'
  // The one page the phone's «Ещё» sheet leads to, so the tab can say it is where you are.
  const access = pathname.startsWith('/access')
  // A conversation ends in its composer, not in text, so the page's own bottom padding
  // would hold the dock up off the edge with a strip of empty paper under it.
  const session = Boolean(matchRoute({ to: '/chat/$sessionId' }))
  // A screen is a page: going to one has to move the reader to it. Without this the caret
  // stays on the link that was clicked, and a screen reader announces nothing at all —
  // the whole app sounds like one page that keeps changing its text.
  const contentRef = useRef<HTMLElement>(null)
  const landed = useRef(false)
  const processing = running.length > 0 && !queue

  useEffect(() => {
    // The first screen is the one the reader arrived at; there is nothing to announce.
    if (!landed.current) {
      landed.current = true
      return
    }
    const active = document.activeElement
    // A screen that has already taken the caret — a composer, a dialog — keeps it: the
    // reader is where the screen meant them to be, and moving them again is a second jump.
    if (active && active !== document.body && contentRef.current?.contains(active)) return
    contentRef.current?.focus({ preventScroll: true })
  }, [pathname])

  if (me.isPending) {
    return (
      <main className="flex min-h-dvh items-center justify-center">
        <Spinner label="Подключаюсь…" />
      </main>
    )
  }

  if (me.isError) {
    if (isUnauthorized(me.error)) return <TokenScreen />
    return (
      <main className="mx-auto w-full max-w-2xl space-y-4 px-5 py-12">
        <ErrorNotice
          error={me.error}
          title="Приложение недоступно"
          onRetry={() => void me.refetch()}
        />
      </main>
    )
  }

  // A skip target, not a control: the ring would draw a box around the whole page, so the
  // target drops it under the same `focus-visible` state the rest of the app rings in.
  const mainClass = `mx-auto w-full max-w-7xl px-4 pb-28 focus-visible:outline-none sm:px-5 md:flex md:flex-1 md:flex-col md:pt-8 ${
    session ? 'md:pb-0' : 'md:pb-16'
  } ${processing ? 'pt-6' : 'pt-[calc(1.5rem+env(safe-area-inset-top))]'}`

  return (
    <div className="min-h-dvh md:flex md:flex-col">
      <a
        href="#content"
        className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-50 focus:rounded-control focus:bg-ink focus:px-3 focus:py-2 focus:text-small focus:text-sheet"
      >
        Перейти к содержимому
      </a>

      {/*
        The header is hidden on a phone, so without this strip a reader who started an
        upload and moved to the chat had no sign that anything was happening. It stays
        until the last file settles and leads to the queue.
      */}
      {processing ? (
        <Link
          to="/queue"
          className="print-hide relative flex min-h-11 items-center gap-2 border-b border-marker bg-marker-soft px-4 pt-[env(safe-area-inset-top)] text-caption text-ink md:hidden"
        >
          <span className="font-medium">Идёт обработка</span>
          {fraction ? (
            <span className="numeric ml-auto font-mono text-ink-soft">
              {processed} из {total}
            </span>
          ) : null}
          <span aria-hidden="true" className={`text-ink-faint ${fraction ? '' : 'ml-auto'}`}>
            ›
          </span>
          {fraction ? (
            <span aria-hidden="true" className="absolute inset-x-0 bottom-0 h-0.5 bg-ink/10">
              <span
                className="block h-full bg-ink/60 transition-[width] duration-500 ease-out-quick"
                style={{ width: `${Math.round((processed / total) * 100)}%` }}
              />
            </span>
          ) : null}
        </Link>
      ) : null}

      <header
        data-app-header="true"
        className="print-hide sticky top-0 z-20 hidden border-b border-rule bg-paper md:block"
      >
        <div className="mx-auto flex w-full max-w-7xl items-center gap-2 px-4 sm:px-5">
          <nav aria-label="Основная навигация" className="flex items-center">
            <Link to="/" className={navClass(chat)} aria-current={chat ? 'page' : undefined}>
              Чат
            </Link>
            <Link
              to="/search"
              className={navClass(search)}
              aria-current={search ? 'page' : undefined}
            >
              Поиск
            </Link>
            <Link
              to="/corpus"
              search={{ limit: CORPUS_PAGE_SIZE }}
              className={navClass(corpus)}
              aria-current={corpus ? 'page' : undefined}
            >
              Документы
            </Link>
            {/* A running job is a fact about the deployment, not a featured control: one
                marker dot on the tab that owns it. A bordered chip here put the accent
                frame next to the search field and outshouted the page's own title. */}
            <Link to="/queue" className={navClass(queue)} aria-current={queue ? 'page' : undefined}>
              Загрузка
              {running.length > 0 ? (
                <>
                  <span aria-hidden="true" className="ml-1.5 size-1.5 rounded-full bg-marker" />
                  <span className="sr-only">
                    {fraction ? `, идёт обработка, ${processed} из ${total}` : ', идёт обработка'}
                  </span>
                </>
              ) : null}
            </Link>
          </nav>

          <div className="ml-auto flex shrink-0 items-center gap-2 py-1.5">
            {/* The palette is only worth having if a reader can find it. The chord is not
                printed here: a shortcut worn permanently in the chrome is a manual page, and
                it doubles the width of a control that is already the loudest thing in the
                strip. It appears on the one moment that matters — pointer or focus on the
                button — and lives inside the palette for the rest of the time.

                It appears *beside* the button, not inside it: shown in the button's own box
                the hint widened it by forty pixels on hover, and the global menu on its right
                jumped under the pointer on the way to it. A hint may appear; a target may not
                move (`docs/design/journal.md`, «форма, которая меняет размер от состояния»).

                The label ends in an ellipsis because the button opens a chooser rather than
                taking the reader anywhere: «Перейти» alone promised navigation and delivered
                an overlay. The word stays — it is the same word the palette calls itself
                («Быстрый переход»), so the pair still reads as one thing; the ellipsis is the
                interface's way of saying "there is a dialogue behind this". */}
            <button
              type="button"
              onClick={openPalette}
              aria-keyshortcuts="Meta+K Control+K"
              title={`Перейти… (${chord('K')})`}
              className="group relative flex min-h-8 items-center gap-1.5 rounded-control border border-rule-strong bg-sheet px-2 text-caption text-ink-soft transition-colors duration-150 ease-out-quick can-hover:border-ink-faint can-hover:text-ink"
            >
              <span>Перейти…</span>
              <span
                aria-hidden="true"
                className="pointer-events-none absolute right-full top-1/2 hidden -translate-y-1/2 items-center gap-0.5 pr-2 hoverable:group-hover:flex group-focus-visible:flex"
              >
                <Kbd>{chord('K')}</Kbd>
              </span>
            </button>
            <AccountMenu />
          </div>
        </div>
      </header>

      <main id="content" ref={contentRef} tabIndex={-1} className={mainClass}>
        <Outlet />
      </main>

      <nav
        aria-label="Основная навигация"
        className="print-hide fixed inset-x-0 bottom-0 z-30 border-t border-rule bg-sheet pb-[env(safe-area-inset-bottom)] md:hidden"
      >
        <div className="mx-auto flex max-w-md">
          <Link to="/" className={tabClass(chat)} aria-current={chat ? 'page' : undefined}>
            <IconChat />
            Чат
          </Link>
          <Link
            to="/search"
            className={tabClass(search)}
            aria-current={search ? 'page' : undefined}
          >
            <IconSearch />
            Поиск
          </Link>
          <Link
            to="/corpus"
            search={{ limit: CORPUS_PAGE_SIZE }}
            className={tabClass(corpus)}
            aria-current={corpus ? 'page' : undefined}
          >
            <IconDocs />
            Документы
          </Link>
          <Link to="/queue" className={tabClass(queue)} aria-current={queue ? 'page' : undefined}>
            <IconUpload />
            Загрузка
          </Link>
          <AccountTab active={access} />
        </div>
      </nav>

      <CommandPalette />
    </div>
  )
}
