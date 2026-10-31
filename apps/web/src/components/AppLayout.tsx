import { Link, Outlet, useMatchRoute } from '@tanstack/react-router'

import { useInfo, useMe } from '@/api/queries'
import { isUnauthorized } from '@/lib/errors'
import { CORPUS_PAGE_SIZE } from '@/lib/search'

import { TokenScreen } from './TokenScreen'
import { Badge, ErrorNotice, Spinner } from './ui'

function navClass(isActive: boolean): string {
  const base = 'rounded-md px-3 py-1.5 text-sm font-medium transition-colors'
  return isActive
    ? `${base} bg-neutral-900 text-white`
    : `${base} text-neutral-600 hover:bg-neutral-200 hover:text-neutral-900`
}

export function AppLayout() {
  const me = useMe()
  const info = useInfo()
  const matchRoute = useMatchRoute()

  if (me.isPending) {
    return (
      <main className="flex min-h-dvh items-center justify-center">
        <Spinner label="Подключаюсь к API…" />
      </main>
    )
  }

  if (me.isError) {
    if (isUnauthorized(me.error)) return <TokenScreen />
    return (
      <main className="mx-auto w-full max-w-2xl space-y-4 px-4 py-10">
        <ErrorNotice error={me.error} title="API недоступен" onRetry={() => void me.refetch()} />
        <p className="text-sm text-neutral-600">
          Проверьте, что <span className="font-mono">ocrrag-api</span> запущен и что dev-сервер
          проксирует его адрес (<span className="font-mono">OCRAG_API</span>).
        </p>
      </main>
    )
  }

  return (
    <div className="min-h-dvh">
      <header className="sticky top-0 z-20 border-b border-neutral-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex w-full max-w-7xl flex-wrap items-center gap-3 px-4 py-3">
          <Link to="/" className="order-1 mr-2 font-mono text-sm font-semibold tracking-tight">
            ocrrag
          </Link>
          <nav className="order-3 flex w-full flex-wrap items-center gap-1 md:order-2 md:w-auto md:flex-1">
            <Link to="/" className={navClass(Boolean(matchRoute({ to: '/', fuzzy: false })))}>
              Чат
            </Link>
            <Link
              to="/corpus"
              search={{ limit: CORPUS_PAGE_SIZE }}
              className={navClass(Boolean(matchRoute({ to: '/corpus' })))}
            >
              Корпус
            </Link>
            <Link to="/queue" className={navClass(Boolean(matchRoute({ to: '/queue' })))}>
              Индексация
            </Link>
            <Link to="/settings" className={navClass(Boolean(matchRoute({ to: '/settings' })))}>
              Настройки
            </Link>
          </nav>
          <div className="order-2 ml-auto flex min-w-0 max-w-full items-center gap-2 text-xs text-neutral-500 md:order-3 md:ml-0">
            {info.data ? (
              <span className="min-w-0 truncate font-mono" title={info.data.namespace}>
                {info.data.namespace}
              </span>
            ) : null}
            <Badge tone={me.data.kind === 'local' ? 'green' : 'blue'}>
              {me.data.kind === 'local' ? 'локальный' : 'токен'}
            </Badge>
          </div>
        </div>
      </header>
      <main className="mx-auto w-full max-w-7xl px-4 py-6">
        <Outlet />
      </main>
    </div>
  )
}
