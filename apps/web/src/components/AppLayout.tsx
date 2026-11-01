import { Link, Outlet, useMatchRoute } from '@tanstack/react-router'

import { useJobs, useMe } from '@/api/queries'
import { isUnauthorized } from '@/lib/errors'
import { openPalette } from '@/lib/palette'
import { CORPUS_PAGE_SIZE } from '@/lib/search'

import { CommandPalette } from './CommandPalette'
import { TokenScreen } from './TokenScreen'
import { ErrorNotice, Spinner } from './ui'

function navClass(isActive: boolean): string {
  const base = 'rounded-md px-3 py-1.5 text-sm font-medium transition-colors'
  return isActive
    ? `${base} bg-neutral-900 text-white`
    : `${base} text-neutral-600 hover:bg-neutral-200 hover:text-neutral-900`
}

function tabClass(isActive: boolean): string {
  const base =
    'flex min-h-14 flex-1 items-center justify-center border-t-2 text-xs font-medium transition-colors'
  return isActive
    ? `${base} border-neutral-900 text-neutral-900`
    : `${base} border-transparent text-neutral-500 hover:text-neutral-800`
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
      <main className="mx-auto w-full max-w-2xl space-y-4 px-4 py-10">
        <ErrorNotice
          error={me.error}
          title="Приложение недоступно"
          onRetry={() => void me.refetch()}
        />
        <p className="text-sm text-neutral-600">
          Проверьте, что оно запущено и доступно с этого устройства.
        </p>
      </main>
    )
  }

  return (
    <div className="min-h-dvh">
      <a
        href="#content"
        className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-50 focus:rounded-md focus:bg-neutral-900 focus:px-3 focus:py-2 focus:text-sm focus:text-white"
      >
        Перейти к содержимому
      </a>

      <header className="sticky top-0 z-20 border-b border-neutral-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex w-full max-w-7xl items-center gap-3 px-4 py-2.5">
          <Link to="/" className="mr-1 text-sm font-semibold tracking-tight">
            ocrrag
          </Link>
          <nav
            aria-label="Основная навигация"
            className="hidden flex-wrap items-center gap-1 md:flex"
          >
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
          {running.length > 0 ? (
            <Link
              to="/queue"
              className="ml-auto shrink-0 rounded-full bg-amber-100 px-3 py-1 text-xs font-medium text-amber-900 hover:bg-amber-200"
              title="Обработка документов идёт"
            >
              Обработка {total > 0 ? `${done}/${total}` : running.length}
            </Link>
          ) : null}
          <button
            type="button"
            onClick={openPalette}
            aria-label="Быстрый переход"
            className={`${
              running.length > 0 ? '' : 'ml-auto'
            } shrink-0 rounded-md border border-neutral-300 px-2 py-1 text-xs text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900`}
          >
            <span aria-hidden="true">Найти</span>
            <kbd
              aria-hidden="true"
              className="ml-1.5 hidden rounded border border-neutral-300 px-1 md:inline"
            >
              ⌘K
            </kbd>
          </button>
        </div>
      </header>

      <main id="content" className="mx-auto w-full max-w-7xl px-4 pb-28 pt-5 md:pb-8">
        <Outlet />
      </main>

      <nav
        aria-label="Основная навигация"
        className="fixed inset-x-0 bottom-0 z-30 border-t border-neutral-200 bg-white/95 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden"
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
