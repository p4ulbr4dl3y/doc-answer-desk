// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { SessionScreen } from './SessionScreen'

const state = vi.hoisted(() => ({
  live: null as unknown,
  shown: [] as unknown[],
}))

vi.mock('@tanstack/react-router', () => ({
  useParams: () => ({ sessionId: 'session-1' }),
  useSearch: () => ({}),
  useNavigate: () => () => undefined,
}))

vi.mock('@/api/queries', () => ({
  can: () => true,
  useMe: () => ({ data: { scopes: ['*'] } }),
  useLiveAsk: () => ({
    live: state.live,
    pending: Boolean(state.live),
    error: null,
    ask: () => Promise.resolve(null),
    cancel: () => undefined,
  }),
  useSession: () => ({
    data: { pages: [] },
    hasNextPage: false,
    isPending: false,
    isError: false,
    error: null,
    refetch: () => undefined,
    isFetchingNextPage: false,
  }),
  usePipeline: () => ({ data: undefined }),
  useDocuments: () => ({
    data: { documents: [], total: 0 },
    isError: false,
    error: null,
    refetch: () => undefined,
  }),
  useRenameSession: () => ({ mutate: () => undefined, isPending: false }),
  useDeleteSession: () => ({ mutate: () => undefined, isPending: false }),
}))

vi.mock('@/features/session/hooks/useSessionTurns', () => ({
  useSessionTurns: () => ({
    shown: state.shown,
    live: state.live,
    fromLive: [],
    outline: [],
    session: { title: 'Диалог', started_at: '2026-11-01T08:00:00Z' },
    messages: state.shown,
    lastSeq: undefined,
    pages: [],
    citationsPresent: false,
  }),
}))

vi.mock('@/features/session/hooks/useSessionSources', () => ({
  useSessionSources: () => ({ documents: new Map(), byKey: new Map(), panelMeta: [] }),
}))

vi.mock('@/features/session/hooks/useDocumentScope', () => ({
  useDocumentScope: () => ({
    docs: [],
    options: [],
    chosen: [],
    full: false,
    narrow: () => undefined,
    addDocument: () => undefined,
    removeDocument: () => undefined,
  }),
}))

vi.mock('@/features/session/hooks/useCitationTabs', () => ({
  useCitationTabs: () => ({
    openKeySet: new Set(),
    openCitations: [],
    activeKey: null,
    openCitation: () => undefined,
    closeCitation: () => undefined,
    closeDock: () => undefined,
  }),
}))

vi.mock('@/features/session/hooks/useSessionScroll', () => ({
  useSessionScroll: () => ({
    composerGap: 0,
    composerRef: { current: null },
    endRef: { current: null },
    messagesRef: { current: null },
    headerRef: { current: null },
    titleGone: false,
    loadEarlier: () => undefined,
    follow: () => undefined,
  }),
}))

vi.mock('@/features/session/hooks/useFeedbackAvailability', () => ({
  useFeedbackAvailability: () => undefined,
}))

vi.mock('@/hooks/useDraft', () => ({
  useDraft: () => ['', () => undefined],
}))

vi.mock('@/hooks/useIndexWorthIt', () => ({
  useIndexWorthIt: () => false,
}))

vi.mock('@/hooks/usePageTitle', () => ({
  usePageTitle: () => undefined,
}))

const QUESTION = 'сколько стоит килограмм сыра'

function streamingTurn() {
  return {
    query: QUESTION,
    steps: [],
    text: '',
    firstRefusal: '',
    deep: null,
    lastEventAt: Date.now(),
    phase: 'streaming',
    messageSeq: 0,
    questionSeq: 0,
    answer: null,
    request: { query: QUESTION, session: 'session-1' },
    startedAt: Date.now(),
  }
}

describe('SessionScreen', () => {
  it('does not call a live turn an empty dialogue', () => {
    state.live = streamingTurn()
    state.shown = []
    render(<SessionScreen />)

    // The live turn is the dialogue while it runs: the empty state must not sit
    // above the question it is already showing.
    expect(screen.getByText(QUESTION)).toBeVisible()
    expect(screen.queryByText('Диалог пуст')).toBeNull()
  })

  it('still calls a dialogue with no turn and no journal empty', () => {
    state.live = null
    state.shown = []
    render(<SessionScreen />)

    expect(screen.getByText('Диалог пуст')).toBeVisible()
  })
})
