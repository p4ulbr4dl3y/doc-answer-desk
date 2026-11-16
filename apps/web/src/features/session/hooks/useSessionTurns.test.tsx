// @vitest-environment jsdom
import { renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { LiveTurn } from '@/api/queries'
import type { SessionMessage } from '@/api/types'

import { useSessionTurns } from './useSessionTurns'

const common = {
  body: [],
  citations: [],
  grounding: 'answerer' as const,
  steps: [],
  fragments_cut: false,
  truncated: false,
  ts: '',
}

const question = {
  ...common,
  seq: 1,
  role: 'user',
  text: 'сроки оплаты',
} as unknown as SessionMessage
const stoppedRecord = {
  ...common,
  seq: 2,
  role: 'assistant',
  text: '',
  question_seq: 1,
  attrs: { error: 'Cancelled', 'ocrrag.question_seq': '1' },
} as unknown as SessionMessage

const frozen: LiveTurn = {
  query: 'сроки оплаты',
  steps: [],
  text: 'Договор говорит',
  firstRefusal: '',
  deep: null,
  lastEventAt: 0,
  phase: 'stopped',
  messageSeq: 0,
  questionSeq: 0,
  answer: null,
  request: { query: 'сроки оплаты', session: 's1' },
  startedAt: 0,
}

/** The one page a screen needs to judge a tail: a `useSession` result is only read. */
function detail(messages: SessionMessage[]) {
  return {
    data: {
      pages: [{ messages, session: { title: 'Диалог', started_at: '' }, next_before: null }],
    },
  } as unknown as Parameters<typeof useSessionTurns>[0]['detail']
}

describe('useSessionTurns and a stopped turn', () => {
  it('keeps the frozen preview until the journal records the stop', () => {
    const { result } = renderHook(() =>
      useSessionTurns({ detail: detail([question]), live: frozen }),
    )
    expect(result.current.live?.phase).toBe('stopped')
    // The question the preview stands for is hidden: it would print twice.
    expect(result.current.shown).toEqual([])
  })

  it('gives the screen back to the dialogue once the stop is recorded', () => {
    const { result } = renderHook(() =>
      useSessionTurns({ detail: detail([question, stoppedRecord]), live: frozen }),
    )
    expect(result.current.live).toBeNull()
    expect(result.current.shown).toEqual([question, stoppedRecord])
  })
})

describe('useSessionTurns and an answered turn', () => {
  it('does not print the journal pair beside the turn that already answered', () => {
    const answer = {
      ...common,
      seq: 2,
      role: 'assistant',
      text: 'Договор говорит',
      question_seq: 1,
    } as unknown as SessionMessage
    const delivered: LiveTurn = {
      ...frozen,
      // A stop on an answer already on screen leaves it an answer, not a stopped turn:
      // the pair below is then this turn's, and printing both would ask twice and answer
      // twice for one question.
      phase: 'done',
      messageSeq: 2,
      questionSeq: 1,
    }

    const { result } = renderHook(() =>
      useSessionTurns({ detail: detail([question, answer]), live: delivered }),
    )
    expect(result.current.shown).toEqual([])
    expect(result.current.live?.phase).toBe('done')
  })
})
