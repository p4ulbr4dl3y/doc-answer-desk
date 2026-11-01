import { Link, Outlet, useMatchRoute } from '@tanstack/react-router'

import { useJobs, useMe } from '@/api/queries'
import { isUnauthorized } from '@/lib/errors'
import { openPalette } from '@/lib/palette'
import { CORPUS_PAGE_SIZE } from '@/lib/search'

import { CommandPalette } from './CommandPalette'
import { TokenScreen } from './TokenScreen'
import { ErrorNotice, Spinner } from './ui'

/** The active tab is underlined at the header's own rule, so the nav reads as a tab set. */
function navClass(isActive: boolean): string {
  const base =
    'flex h-14 items-center px-2.5 text-[13px] transition-colors duration-150 ease-out-quick'
  return isActive
    ? `${base} text-ink font-medium shadow-[inset_0_-2px_0_var(--color-ink)]`
    : `${base} text-ink-soft hover:text-ink`
}

function tabClass(isActive: boolean): string {
  const base =
    'flex min-h-14 flex-1 items-center justify-center text-[11px] font-medium tracking-wide transition-colors duration-150 ease-out-quick'
  return isActive
    ? `${base} text-ink shadow-[inset_0_2px_0_var(--color-ink)]`
    : `${base} text-ink-faint hover:text-ink`
}

export function AppLayout() {
  const me = useMe()
  const matchRoute = useMatchRoute()
  const jobs = useJobs(Boolean(me.data))
  const running = (jobs.data?.jobs ?? []).filter(
    (job) => job.state === 'queued' || job.state === 'running',
  )
  const done = running.reduce(
    (sum, job) => sum + Math.min(job.processed, job.total ?? job.processed),
    0,
  )
  const total = running.reduce((sum, job) => sum + (job.total ?? job.processed), 0)

  const chat = Boolean(matchRoute({ to: '/' }))
  const search = Boolean(matchRoute({ to: '/search' }))
  const corpus = Boolean(matchRoute({ to: '/corpus' }))
  const queue = Boolean(matchRoute({ to: '/queue' }))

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
        <p className="text-sm text-ink-soft">
          Проверьте, что оно запущено и доступно с этого устройства.
        </p>
      </main>
    )
  }

  return (
    <div className="min-h-dvh">
      <a
        href="#content"
        className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-50 focus:rounded-control focus:bg-ink focus:px-3 focus:py-2 focus:text-sm focus:text-sheet"
      >
        Перейти к содержимому
      </a>

      <header className="sticky top-0 z-20 border-b border-rule bg-paper/92 backdrop-blur">
        <div className="mx-auto flex w-full max-w-6xl items-center gap-1 px-4 sm:px-5">
          <Link
            to="/"
            aria-label="ocrrag, на главную"
            className="mr-3 flex min-h-11 shrink-0 items-center gap-1.5 font-mono text-[13px] font-semibold tracking-tight text-ink"
          >
            ocrrag
            <span aria-hidden="true" className="mb-1 block size-1.5 bg-marker" />
          </Link>
          <nav aria-label="Основная навигация" className="hidden items-center md:flex">
            <Link to="/" className={navClass(chat)}>
              Чат
            </Link>
            <Link to="/search" className={navClass(search)}>
              Поиск
            </Link>
            <Link to="/corpus" search={{ limit: CORPUS_PAGE_SIZE }} className={navClass(corpus)}>
              Документы
            </Link>
            <Link to="/queue" className={navClass(queue)}>
              Загрузка
            </Link>
          </nav>
          <div className="ml-auto flex shrink-0 items-center gap-2 py-2">
            {running.length > 0 ? (
              <Link
                to="/queue"
                className="numeric rounded-control border border-marker bg-marker-soft px-2 py-1 font-mono text-[11px] text-ink transition-colors hover:bg-marker/60"
                title="Обработка документов идёт"
              >
                Обработка {total > 0 ? `${done}/${total}` : running.length}
              </Link>
            ) : null}
            <button
              type="button"
              onClick={openPalette}
              aria-label="Быстрый переход"
              className="flex min-h-11 items-center gap-2 rounded-control border border-rule-strong bg-sheet px-2.5 py-1 text-[11px] text-ink-soft transition-colors duration-150 ease-out-quick hover:border-ink-faint hover:text-ink md:min-h-0"
            >
              <span aria-hidden="true">Найти</span>
              <kbd
                aria-hidden="true"
                className="hidden rounded-[2px] border border-rule px-1 font-mono text-[11px] text-ink-faint md:inline"
              >
                ⌘K
              </kbd>
            </button>
          </div>
        </div>
      </header>

      <main id="content" className="mx-auto w-full max-w-6xl px-4 pb-28 pt-6 sm:px-5 md:pb-14">
        <Outlet />
      </main>

      <nav
        aria-label="Основная навигация"
        className="fixed inset-x-0 bottom-0 z-30 border-t border-rule bg-sheet/95 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden"
      >
        <div className="mx-auto flex max-w-md">
          <Link to="/" className={tabClass(chat)} aria-current={chat ? 'page' : undefined}>
            Чат
          </Link>
          <Link
            to="/search"
            className={tabClass(search)}
            aria-current={search ? 'page' : undefined}
          >
            Поиск
          </Link>
          <Link
            to="/corpus"
            search={{ limit: CORPUS_PAGE_SIZE }}
            className={tabClass(corpus)}
            aria-current={corpus ? 'page' : undefined}
          >
            Документы
          </Link>
          <Link to="/queue" className={tabClass(queue)} aria-current={queue ? 'page' : undefined}>
            Загрузка
          </Link>
        </div>
      </nav>

      <CommandPalette />
    </div>
  )
}
