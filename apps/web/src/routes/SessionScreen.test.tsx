// @vitest-environment jsdom
import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SessionScreen } from './SessionScreen'

const state = vi.hoisted(() => ({
  sessionId: 'session-1',
  live: null as unknown,
  shown: [] as unknown[],
  outline: [] as { seq: number; text: string; number: number }[],
  showIndex: false,
  openCitations: [] as unknown[],
  /** The dialogues this screen asked to rejoin, the question, and when it was asked. */
  attached: [] as [string, string, number | undefined][],
  /** The bodies this screen sent as questions or retries. */
  asked: [] as unknown[],
  /** Whether the pipeline holds a deeper second answerer. */
  escalation: '' as string,
}))

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to }: { children: React.ReactNode; to: string }) => (
    <a href={to}>{children}</a>
  ),
  useParams: () => ({ sessionId: state.sessionId }),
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
    ask: (body: unknown) => {
      state.asked.push(body)
      return Promise.resolve(null)
    },
    attach: (session: string, query: string, startedAt?: number) => {
      state.attached.push([session, query, startedAt])
      return Promise.resolve(null)
    },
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
  usePipeline: () => ({ data: state.escalation ? { escalation: state.escalation } : undefined }),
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
    outline: state.outline,
    session: { title: 'Диалог', started_at: '2026-11-01T08:00:00Z' },
    messages: state.shown,
    lastSeq: undefined,
    pages: [],
    citationsPresent: false,
  }),
}))

vi.mock('@/features/session/hooks/useSessionSources', () => ({
  useSessionSources: () => ({ documents: new Map(), byKey: new Map(), panelMeta: new Map() }),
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
    openCitations: state.openCitations,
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
  useIndexWorthIt: () => state.showIndex,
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

function message(
  seq: number,
  role: 'user' | 'assistant',
  text: string,
  ts = '2026-11-14T09:00:00Z',
) {
  return { seq, role, text, ts, citations: [], attrs: {} }
}

beforeEach(() => {
  state.sessionId = 'session-1'
  state.outline = []
  state.showIndex = false
  state.openCitations = []
  state.attached = []
  state.asked = []
  state.escalation = ''
})

afterEach(() => {
  vi.useRealTimers()
})

/** The progress list is late and the silence clock is long: both have to pass. */
async function waitOutSilence() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1000)
  })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(31_000)
  })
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

  it('joins a turn a reload finds still unanswered', () => {
    state.live = null
    state.shown = [message(4, 'user', QUESTION)]
    render(<SessionScreen />)

    // The question is already in the journal and nothing follows it: the turn may still
    // be running on the server, so the screen watches it instead of asking it again.
    // The journal's timestamp travels with it: the wait began then, not when the page did.
    expect(state.attached).toEqual([['session-1', QUESTION, Date.parse('2026-11-14T09:00:00Z')]])
  })

  it('does not join a question the journal already answered', () => {
    state.live = null
    state.shown = [message(4, 'user', QUESTION), message(5, 'assistant', 'Сыр стоит 900')]
    render(<SessionScreen />)

    expect(state.attached).toEqual([])
  })

  it('joins the next dialogue even when its question has the same number', () => {
    state.live = null
    state.shown = [message(4, 'user', QUESTION)]
    const { rerender } = render(<SessionScreen />)
    expect(state.attached).toHaveLength(1)

    // A command-palette jump reuses this route without remounting, and every dialogue
    // numbers its own messages: remembering the join by sequence alone would skip the
    // second dialogue's turn and leave it on screen as an unanswered question.
    state.sessionId = 'session-2'
    state.shown = [message(4, 'user', 'а сколько стоит сыр?')]
    rerender(<SessionScreen />)

    expect(state.attached).toEqual([
      ['session-1', QUESTION, Date.parse('2026-11-14T09:00:00Z')],
      ['session-2', 'а сколько стоит сыр?', Date.parse('2026-11-14T09:00:00Z')],
    ])
  })

  it('retries a turn with the request that made it, not an attach body', async () => {
    vi.useFakeTimers()
    const request = {
      query: QUESTION,
      session: 'session-1',
      documentIds: ['doc-1'],
      k: 5,
      escalation: 'auto' as const,
    }
    state.shown = []
    state.live = {
      ...streamingTurn(),
      request,
      steps: [{ step: 1, kind: 'generate', query: '', hits: [], durationMs: 0 }],
    }
    render(<SessionScreen />)
    await waitOutSilence()

    await act(async () => {
      screen.getByRole('button', { name: 'Повторить' }).click()
    })
    // The same question with the same `k`, documents and escalation: a retry is not a new
    // question, and a joined turn's body without them answers 409 while the turn runs.
    expect(state.asked).toEqual([request])
  })

  it('does not offer a retry for a turn the screen only joined', async () => {
    vi.useFakeTimers()
    state.shown = []
    state.live = {
      ...streamingTurn(),
      // A joined turn carries no request: the journal keeps the question, not its knobs.
      request: null,
      steps: [{ step: 1, kind: 'generate', query: '', hits: [], durationMs: 0 }],
    }
    render(<SessionScreen />)
    await waitOutSilence()

    expect(screen.getByText('Модель не отвечает')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Повторить' })).toBeNull()
    expect(state.asked).toEqual([])
  })

  it('still calls a dialogue with no turn and no journal empty', () => {
    state.live = null
    state.shown = []
    render(<SessionScreen />)

    expect(screen.getByText('Диалог пуст')).toBeVisible()
  })

  it('keeps the main column first when only the question index occupies the rail', () => {
    state.live = null
    state.shown = [message(1, 'user', QUESTION), message(2, 'assistant', 'Ответ')]
    state.outline = [{ seq: 1, text: QUESTION, number: 1 }]
    state.showIndex = true
    state.openCitations = []
    const { container } = render(<SessionScreen />)

    const mainCol = container.querySelector('.max-w-measure')
    expect(mainCol?.className).not.toContain('2xl:order-2')
  })

  it('keeps QuestionMap visible up to 2xl when both index and VerificationDock are active', () => {
    state.live = null
    state.shown = [message(1, 'user', QUESTION), message(2, 'assistant', 'Ответ')]
    state.outline = [{ seq: 1, text: QUESTION, number: 1 }]
    state.showIndex = true
    state.openCitations = [
      {
        chunk_id: 'c1',
        document_id: 'd1',
        page_from: 0,
        page_to: 0,
        snippet: 'Фрагмент',
        source: 'upload:doc.pdf',
        block_ids: [],
        claim: 'Факт',
        document_title: 'Документ',
        page_count: 1,
      },
    ]
    const { container } = render(<SessionScreen />)

    const mainCol = container.querySelector('.max-w-measure')
    expect(mainCol?.className).toContain('2xl:order-2')
    const strip = screen.getByRole('button', { name: /Вопросы/ }).parentElement
    expect(strip?.className).toContain('2xl:hidden')
    expect(strip?.className).not.toContain('lg:hidden')
  })

  it('keeps messages container spacing identical between stopped LiveAnswer and settled ChatMessages', () => {
    state.shown = [message(1, 'user', 'Первый вопрос'), message(2, 'assistant', 'Первый ответ')]
    state.live = {
      ...streamingTurn(),
      phase: 'stopped',
    }
    const { container, rerender } = render(<SessionScreen />)

    const liveContainer = container.querySelector('.\\[overflow-anchor\\:none\\]')
    const liveClass = liveContainer?.className ?? ''
    expect(liveClass).toContain('gap-8')
    expect(liveClass).not.toContain('pb-6')

    state.live = null
    state.shown = [
      ...state.shown,
      message(3, 'user', QUESTION),
      {
        seq: 4,
        role: 'assistant',
        text: '',
        ts: '2026-11-14T09:00:05Z',
        citations: [],
        attrs: { error: 'Cancelled' },
      },
    ]
    rerender(<SessionScreen />)

    const settledContainer = container.querySelector('.\\[overflow-anchor\\:none\\]')
    expect(settledContainer?.className).toBe(liveClass)
  })

  it('sends clarify chip clicks without forcing deep-pass escalation', async () => {
    state.live = null
    state.escalation = 'deep'
    state.shown = [
      message(1, 'user', 'Кто назначает РП?'),
      {
        seq: 2,
        question_seq: 1,
        role: 'assistant',
        text: 'Уточните дирекцию.',
        ts: '2026-11-14T09:00:02Z',
        citations: [],
        attrs: {},
        decision: 'clarify',
        clarify_options: ['Дирекция ИБ', 'Техническая дирекция'],
      },
    ]
    render(<SessionScreen />)

    await act(async () => {
      screen.getByRole('button', { name: 'Дирекция ИБ' }).click()
    })

    expect(state.asked).toEqual([
      {
        query: 'Дирекция ИБ',
        session: 'session-1',
        documentIds: [],
        k: undefined,
        candidates: undefined,
        maxPerDocument: undefined,
        escalation: 'off',
      },
    ])
  })
})
