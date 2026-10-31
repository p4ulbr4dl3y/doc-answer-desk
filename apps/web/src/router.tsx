import { createRootRoute, createRoute, createRouter, Link } from '@tanstack/react-router'

import { AppLayout } from '@/components/AppLayout'
import { EmptyState, ErrorNotice } from '@/components/ui'
import { corpusSearch, documentSearch, queueSearch } from '@/lib/search'
import { CorpusScreen } from '@/routes/CorpusScreen'
import { DocumentScreen } from '@/routes/DocumentScreen'
import { NewChatScreen } from '@/routes/NewChatScreen'
import { QueueScreen } from '@/routes/QueueScreen'
import { SessionScreen } from '@/routes/SessionScreen'
import { SettingsScreen } from '@/routes/SettingsScreen'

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
        <Link to="/" className="text-sm font-medium text-sky-800 hover:underline">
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
})

const newChatRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/',
  component: NewChatScreen,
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

const settingsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/settings',
  component: SettingsScreen,
})

const routeTree = rootRoute.addChildren([
  newChatRoute,
  sessionRoute,
  corpusRoute,
  documentRoute,
  queueRoute,
  settingsRoute,
])

export const router = createRouter({
  routeTree,
  defaultPreload: 'intent',
  defaultErrorComponent: ScreenError,
  defaultNotFoundComponent: NotFound,
})

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}
