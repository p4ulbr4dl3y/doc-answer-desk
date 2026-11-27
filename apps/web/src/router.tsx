import {
  createRootRoute,
  createRoute,
  createRouter,
  lazyRouteComponent,
  Link,
  notFound,
} from '@tanstack/react-router'

import { AppLayout } from '@/components/AppLayout'
import { ScreenError } from '@/components/ScreenError'
import { EmptyState } from '@/components/ui'
import { usePageTitle } from '@/hooks/usePageTitle'
import { isSessionId } from '@/lib/ids'
import {
  chatSearch,
  corpusSearch,
  documentSearch,
  queueSearch,
  searchSearch,
  parseSearch,
  stringifySearch,
} from '@/lib/search'

/*
 * Screens load on demand: the chat is the only screen most readers ever open, and the
 * document reader is the heaviest of them. The shell - header, nav, palette - stays in the
 * first chunk, so navigating never shows an empty frame.
 */
const NewChatScreen = lazyRouteComponent(() => import('@/routes/NewChatScreen'), 'NewChatScreen')
const SessionScreen = lazyRouteComponent(() => import('@/routes/SessionScreen'), 'SessionScreen')
const SearchScreen = lazyRouteComponent(() => import('@/routes/SearchScreen'), 'SearchScreen')
const CorpusScreen = lazyRouteComponent(() => import('@/routes/CorpusScreen'), 'CorpusScreen')
const DocumentScreen = lazyRouteComponent(() => import('@/routes/DocumentScreen'), 'DocumentScreen')
const QueueScreen = lazyRouteComponent(() => import('@/routes/QueueScreen'), 'QueueScreen')
const QualityDeskScreen = lazyRouteComponent(
  () => import('@/routes/QualityDeskScreen'),
  'QualityDeskScreen',
)
const AccessScreen = lazyRouteComponent(() => import('@/routes/AccessScreen'), 'AccessScreen')

function NotFound() {
  usePageTitle('Страница не найдена')
  return (
    <EmptyState
      title="Страница не найдена"
      titleAs="h1"
      action={
        <Link
          to="/"
          className="text-small font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 can-hover:decoration-ink"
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
  // The rule for a session id is the server's (`PATTERNS.sessionId` in `lib/wire.ts`), and a
  // link that breaks it cannot name a dialogue: a stale bookmark or a hand-edited URL would
  // otherwise ask the API about a session that was never minted and read the answer as a
  // failure of the app. The screen is not rendered, so no request is made.
  beforeLoad: ({ params }) => {
    if (!isSessionId(params.sessionId)) throw notFound()
  },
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

const qualityRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/quality',
  component: QualityDeskScreen,
})

const accessRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/access',
  component: AccessScreen,
})

export const routeTree = rootRoute.addChildren([
  newChatRoute,
  searchRoute,
  sessionRoute,
  corpusRoute,
  documentRoute,
  queueRoute,
  qualityRoute,
  accessRoute,
])

export const router = createRouter({
  routeTree,
  defaultPreload: 'intent',
  defaultErrorComponent: ScreenError,
  defaultNotFoundComponent: NotFound,
  parseSearch,
  stringifySearch,
})

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}
