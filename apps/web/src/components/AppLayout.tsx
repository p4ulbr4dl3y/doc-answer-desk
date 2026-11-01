import { Link, Outlet, useMatchRoute } from '@tanstack/react-router'

import { useJobs, useMe } from '@/api/queries'
import { isUnauthorized } from '@/lib/errors'
import { openPalette } from '@/lib/palette'
import { CORPUS_PAGE_SIZE } from '@/lib/search'

import { CommandPalette } from './CommandPalette'
import { TokenScreen } from './TokenScreen'
import { ErrorNotice, Kbd, Spinner } from './ui'

/** The active tab is underlined at the header's own rule, so the nav reads as a tab set. */
function navClass(isActive: boolean): string {
  const base =
    'flex h-14 items-center px-3 text-small transition-colors duration-150 ease-out-quick'
  return isActive
    ? `${base} font-medium text-ink shadow-[inset_0_-2px_0_var(--color-ink)]`
    : `${base} text-ink-soft can-hover:text-ink`
}

function tabClass(isActive: boolean): string {
  const base =
    'flex min-h-14 flex-1 flex-col items-center justify-center gap-0.5 text-caption font-medium transition-colors duration-150 ease-out-quick'
  return isActive
    ? `${base} text-ink shadow-[inset_0_2px_0_var(--color-ink)]`
    : `${base} text-ink-faint can-hover:text-ink`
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
  const matchRoute = useMatchRoute()
  const jobs = useJobs(Boolean(me.data))
  const running = (jobs.data?.jobs ?? []).filter(
    (job) => job.state === 'queued' || job.state === 'running',
  )
  const processed = running.reduce(
    (sum, job) => sum + Math.min(job.processed, job.total ?? job.processed),
    0,
  )
  const total = running.reduce((sum, job) => sum + (job.total ?? job.processed), 0)

  const chat = Boolean(matchRoute({ to: '/' }))
  const search = Boolean(matchRoute({ to: '/search' }))
  const corpus = Boolean(matchRoute({ to: '/corpus' }))
  const queue = Boolean(matchRoute({ to: '/queue' }))
  const processing = running.length > 0 && !queue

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

  return (
    <div className="min-h-dvh">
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
          <span aria-hidden="true" className="size-1.5 animate-pulse rounded-full bg-ink" />
          <span className="font-medium">Идёт обработка</span>
          <span className="numeric ml-auto font-mono text-ink-soft">
            {total > 0 ? `${processed} из ${total}` : `${running.length}`}
          </span>
          <span aria-hidden="true" className="text-ink-faint">
            ›
          </span>
          {total > 0 ? (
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
        className="print-hide sticky top-0 z-20 hidden border-b border-rule bg-paper/92 backdrop-blur md:block"
      >
        <div className="mx-auto flex w-full max-w-6xl items-center gap-2 px-4 sm:px-5">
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
            <Link to="/queue" className={navClass(queue)} aria-current={queue ? 'page' : undefined}>
              Загрузка
            </Link>
          </nav>

          <div className="ml-auto flex shrink-0 items-center gap-2 py-1.5">
            {/* The palette is only worth having if a reader can find it: the shortcut is
                written on the button, so the keyboard path and the mouse path meet here. */}
            <button
              type="button"
              onClick={openPalette}
              className="flex min-h-8 items-center gap-2 rounded-control border border-rule-strong bg-sheet px-2 text-caption text-ink-soft transition-colors duration-150 ease-out-quick can-hover:border-ink-faint can-hover:text-ink"
            >
              <IconSearch />
              <span>Найти</span>
              <span aria-hidden="true" className="ml-1 hidden items-center gap-1 lg:flex">
                <Kbd>Ctrl</Kbd>
                <Kbd>K</Kbd>
              </span>
            </button>
            {running.length > 0 ? (
              <Link
                to="/queue"
                className="numeric flex min-h-11 items-center gap-1.5 rounded-control border border-marker bg-marker-soft px-2 text-caption text-ink transition-colors can-hover:bg-marker/60 md:min-h-8"
                title="Обработка документов идёт"
              >
                <span aria-hidden="true" className="size-1.5 animate-pulse rounded-full bg-ink" />
                <span className="hidden sm:inline">Идёт обработка</span>
                <span>{total > 0 ? `${processed}/${total}` : running.length}</span>
              </Link>
            ) : null}
          </div>
        </div>
      </header>

      <main
        id="content"
        className={`mx-auto w-full max-w-6xl px-4 pb-28 sm:px-5 md:pb-16 md:pt-8 ${
          processing ? 'pt-6' : 'pt-[calc(1.5rem+env(safe-area-inset-top))]'
        }`}
      >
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
        </div>
      </nav>

      <CommandPalette />
    </div>
  )
}
