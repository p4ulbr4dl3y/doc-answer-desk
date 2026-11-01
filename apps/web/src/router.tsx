import { createRootRoute, createRoute, createRouter, Link } from '@tanstack/react-router'

import { AppLayout } from '@/components/AppLayout'
import { EmptyState, ErrorNotice } from '@/components/ui'
import {
  chatSearch,
  corpusSearch,
  documentSearch,
  queueSearch,
  searchSearch,
  stringifySearch,
} from '@/lib/search'
import { CorpusScreen } from '@/routes/CorpusScreen'
import { DocumentScreen } from '@/routes/DocumentScreen'
import { NewChatScreen } from '@/routes/NewChatScreen'
import { QueueScreen } from '@/routes/QueueScreen'
import { SearchScreen } from '@/routes/SearchScreen'
import { SessionScreen } from '@/routes/SessionScreen'

function ScreenError({ error, reset }: { error: unknown; reset: () => void }) {
  return (
    <div className="mx-auto w-full max-w-2xl px-4 py-10">
      <ErrorNotice error={error} title="Экран не отрисовался" onRetry={reset} />
    </div>
  )
}

function NotFound() {
  return (
    <EmptyState
      title="Страница не найдена"
      action={
        <Link
          to="/"
          className="text-[13px] font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 hover:decoration-ink"
        >
          Вернуться в чат
        </Link>
      }
    >
      Такого маршрута нет. Возможно, ссылка устарела.
    </EmptyState>
  )
}

const rootRoute = createRootRoute({
  component: AppLayout,
  notFoundComponent: NotFound,
  validateSearch: chatSearch,
})

const newChatRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/',
  component: NewChatScreen,
})

const searchRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/search',
  validateSearch: searchSearch,
  component: SearchScreen,
})

const sessionRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/chat/$sessionId',
  component: SessionScreen,
})

const corpusRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/corpus',
  validateSearch: corpusSearch,
  component: CorpusScreen,
})

const documentRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/corpus/$documentId',
  validateSearch: documentSearch,
  component: DocumentScreen,
})

const queueRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/queue',
  validateSearch: queueSearch,
  component: QueueScreen,
})

const routeTree = rootRoute.addChildren([
  newChatRoute,
  searchRoute,
  sessionRoute,
  corpusRoute,
  documentRoute,
  queueRoute,
])

export const router = createRouter({
  routeTree,
  defaultPreload: 'intent',
  defaultErrorComponent: ScreenError,
  defaultNotFoundComponent: NotFound,
  stringifySearch,
})

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}
