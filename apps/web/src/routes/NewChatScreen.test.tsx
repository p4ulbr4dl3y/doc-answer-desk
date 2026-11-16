// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { Citation } from '@/api/types'
import { NewChatScreen } from './NewChatScreen'

const CITATION: Citation = {
  chunk_id: 'c1',
  document_id: 'doc-1',
  page_from: 0,
  page_to: 0,
  snippet: 'Оплата производится в течение десяти дней.',
  snippet_plain: 'Оплата производится в течение десяти дней.',
  source: 'upload:dogovor.pdf',
  block_ids: [],
  claim: 'Оплата в 10 дней.',
  document_title: 'Договор',
  file_label: 'dogovor.pdf',
  page_count: 2,
  evidence_empty: false,
  evidence_spans: [],
  evidence_terms: [],
  evidence_trivial: false,
  highlight_terms: [],
}

const state = vi.hoisted(() => ({
  live: null as unknown,
  search: {} as { open?: string[]; tab?: string; q?: string; docs?: string[] },
}))

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to }: { children: React.ReactNode; to: string }) => (
    <a href={to}>{children}</a>
  ),
  useSearch: () => state.search,
  useNavigate: () => () => undefined,
}))

vi.mock('@/api/queries', () => ({
  can: () => true,
  useMe: () => ({ data: { scopes: ['*'] } }),
  useDocuments: () => ({
    data: { documents: [], total: 0 },
    isError: false,
    error: null,
    refetch: () => undefined,
  }),
  useLiveAsk: () => ({
    live: state.live,
    pending: Boolean(state.live),
    error: null,
    ask: () => Promise.resolve(null),
    attach: () => Promise.resolve(null),
    cancel: () => undefined,
  }),
  useSessions: () => ({ data: { sessions: [] }, isPending: false, isError: false }),
}))

vi.mock('@/hooks/useDraft', () => ({
  useDraft: () => ['', () => undefined],
}))

vi.mock('@/hooks/usePageTitle', () => ({
  usePageTitle: () => undefined,
}))

vi.mock('@/components/RecentDialogs', () => ({
  RecentDialogs: () => <div data-testid="recent-dialogs">Недавние</div>,
}))

beforeEach(() => {
  state.live = null
  state.search = {}
})

afterEach(() => {
  cleanup()
})

describe('NewChatScreen', () => {
  it('renders VerificationDock and hides RecentDialogs when a live citation is open', () => {
    state.live = {
      query: 'какие сроки оплаты?',
      steps: [],
      text: 'Оплата в 10 дней [c1].',
      firstRefusal: '',
      deep: null,
      lastEventAt: Date.now(),
      phase: 'done',
      messageSeq: 1,
      questionSeq: 1,
      answer: {
        answer: {
          text: 'Оплата в 10 дней [c1].',
          citations: [CITATION],
          refusal: false,
        },
        session_id: 's1',
      },
      request: null,
      startedAt: Date.now(),
    }
    state.search = { open: ['doc-1:0:0:c1'], tab: 'doc-1:0:0:c1' }

    const { container } = render(<NewChatScreen />)

    expect(screen.getByRole('complementary', { name: 'Проверка источников' })).toBeInTheDocument()
    expect(screen.queryByTestId('recent-dialogs')).not.toBeInTheDocument()
    const dock = container.querySelector('.composer-dock')
    expect(dock?.className).toContain('max-lg:hidden')
    expect(dock?.className).toContain('bottom-[calc(3.5rem+1px+env(safe-area-inset-bottom))]')
  })
})
