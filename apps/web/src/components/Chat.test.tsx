// @vitest-environment jsdom
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { LiveTurn } from '@/api/queries'
import type { Citation, SessionMessage } from '@/api/types'

import { ChatMessages, LiveAnswer } from './Chat'

afterEach(() => {
  vi.useRealTimers()
})

function messages(questionSeq: number | undefined): SessionMessage[] {
  const common = {
    body: [],
    citations: [],
    grounding: 'answerer' as const,
    steps: [],
    fragments_cut: false,
    truncated: false,
    ts: '',
  }
  return [
    { ...common, seq: 1, role: 'user', text: 'Первый вопрос' },
    { ...common, seq: 2, role: 'user', text: 'Второй вопрос' },
    {
      ...common,
      seq: 3,
      role: 'assistant',
      text: 'Нет ответа',
      refused: true,
      question_seq: questionSeq,
    },
  ] as unknown as SessionMessage[]
}

describe('ChatMessages question identity', () => {
  it('retries the referenced question, not the most recent interleaved question', async () => {
    const ask = vi.fn()
    render(
      <ChatMessages
        messages={messages(1)}
        documents={new Map()}
        onSelect={() => undefined}
        canEscalate
        onAsk={ask}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Спросить глубже' }))
    expect(ask).toHaveBeenCalledWith('Первый вопрос')
  })

  it('does not offer a retry against a different question when the referenced one is absent', () => {
    render(
      <ChatMessages
        messages={messages(99)}
        documents={new Map()}
        onSelect={() => undefined}
        canEscalate
        onAsk={() => undefined}
      />,
    )
    expect(screen.queryByRole('button', { name: 'Спросить глубже' })).not.toBeInTheDocument()
  })

  it('keeps sequential compatibility with older answers', async () => {
    const ask = vi.fn()
    render(
      <ChatMessages
        messages={messages(undefined)}
        documents={new Map()}
        onSelect={() => undefined}
        canEscalate
        onAsk={ask}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Спросить глубже' }))
    expect(ask).toHaveBeenCalledWith('Второй вопрос')
  })
})

/** A turn the journal closed without an answer: the code is all the record kept. */
function closedTurn(code: string): SessionMessage[] {
  const common = {
    body: [],
    citations: [],
    grounding: 'answerer' as const,
    steps: [],
    fragments_cut: false,
    truncated: false,
    ts: '',
  }
  return [
    { ...common, seq: 1, role: 'user', text: 'Первый вопрос' },
    {
      ...common,
      seq: 2,
      role: 'assistant',
      text: '',
      question_seq: 1,
      attrs: { error: code, 'ocrrag.question_seq': '1' },
    },
  ] as unknown as SessionMessage[]
}

describe('ChatMessages unfinished turns', () => {
  it('says what ended a failed turn and asks the same question again', async () => {
    const ask = vi.fn()
    render(
      <ChatMessages
        messages={closedTurn('TransientError')}
        documents={new Map()}
        onSelect={() => undefined}
        onAsk={ask}
      />,
    )
    expect(screen.getByText('Ответ не получен')).toBeInTheDocument()
    expect(
      screen.getByText('Модель или хранилище не ответили. Попробуйте ещё раз.'),
    ).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Повторить вопрос' }))
    expect(ask).toHaveBeenCalledWith('Первый вопрос')
  })

  it('does not offer a retry on a stopped turn: the question is already journaled', () => {
    render(
      <ChatMessages
        messages={closedTurn('Cancelled')}
        documents={new Map()}
        onSelect={() => undefined}
        onAsk={() => undefined}
      />,
    )
    expect(screen.getByText('Ответ остановлен')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Повторить вопрос' })).not.toBeInTheDocument()
  })

  it('names a question that never got a turn instead of leaving it unanswered', async () => {
    const ask = vi.fn()
    const common = {
      body: [],
      citations: [],
      grounding: 'answerer' as const,
      steps: [],
      fragments_cut: false,
      truncated: false,
      ts: '',
    }
    render(
      <ChatMessages
        messages={
          [
            { ...common, seq: 1, role: 'user', text: 'Первый вопрос' },
          ] as unknown as SessionMessage[]
        }
        documents={new Map()}
        onSelect={() => undefined}
        onAsk={ask}
      />,
    )
    expect(screen.getByText('Ответ не получен')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Повторить вопрос' }))
    expect(ask).toHaveBeenCalledWith('Первый вопрос')
  })
})

/** The deeper pass's account of itself, as both the wire and the journal keep it. */
const REFUSAL = 'В документах нет сведений о сроке действия.'
const DEEP_ANSWER = 'Оплата идёт двумя частями, срок не назван.'

function escalation(outcome: 'answered' | 'refused' | 'failed' = 'answered') {
  return {
    answerer: 'deep',
    outcome,
    first_refusal: 'В документах нет сведений о сроке действия.',
    prior_chunks: 4,
    seconds: 42,
    error: '',
  }
}

function liveTurn(overrides: Partial<LiveTurn> = {}): LiveTurn {
  return {
    query: 'сроки оплаты',
    steps: [],
    text: '',
    firstRefusal: '',
    deep: null,
    lastEventAt: Date.now(),
    phase: 'streaming',
    messageSeq: 0,
    questionSeq: 0,
    answer: null,
    request: { query: 'сроки оплаты', session: 's1' },
    startedAt: Date.now(),
    ...overrides,
  }
}

function liveAnswer(text: string, overrides: Partial<LiveTurn> = {}): LiveTurn {
  return liveTurn({
    text,
    deep: { startedAt: 0 },
    phase: 'done',
    messageSeq: 5,
    questionSeq: 2,
    answer: {
      namespace: 'default',
      session: 's1',
      message_seq: 5,
      question_seq: 2,
      answer: {
        text,
        body: [],
        citations: [],
        grounding: 'answerer',
        steps: [],
        fragments_cut: false,
        truncated: false,
        escalation: escalation(),
        decision: '',
        clarify_options: [],
        ticket_id: '',
        ticket_number: '',
        ticket_email_to: '',
        ticket_email_subject: '',
      },
    },
    ...overrides,
  })
}

function showLive(turn: LiveTurn, handlers: { onAsk?: () => void; onRetry?: () => void } = {}) {
  return render(
    <LiveAnswer
      turn={turn}
      documents={new Map()}
      onSelect={() => undefined}
      onAsk={handlers.onAsk}
      onRetry={handlers.onRetry}
    />,
  )
}

describe('ChatMessages and a deep pass read back from the journal', () => {
  it('keeps the refusal the deeper answerer was given above its answer', () => {
    const common = {
      body: [],
      citations: [],
      grounding: 'answerer' as const,
      steps: [],
      fragments_cut: false,
      truncated: false,
      ts: '',
    }
    render(
      <ChatMessages
        messages={
          [
            { ...common, seq: 1, role: 'user', text: 'сроки оплаты' },
            {
              ...common,
              seq: 2,
              role: 'assistant',
              text: DEEP_ANSWER,
              question_seq: 1,
              escalation: escalation(),
            },
          ] as unknown as SessionMessage[]
        }
        documents={new Map()}
        onSelect={() => undefined}
      />,
    )

    // A reload has no live turn to fold the refusal, and the two passes are one record:
    // without this the refusal is lost and the answer reads as one sheet.
    expect(screen.getByText(REFUSAL)).toBeVisible()
    expect(screen.getByText(DEEP_ANSWER)).toBeVisible()
  })

  it('does not print the first refusal twice when the deep pass produced nothing', () => {
    const common = {
      body: [],
      citations: [],
      grounding: 'answerer' as const,
      steps: [],
      fragments_cut: false,
      truncated: false,
      ts: '',
    }
    render(
      <ChatMessages
        messages={
          [
            { ...common, seq: 1, role: 'user', text: 'сроки оплаты' },
            {
              ...common,
              seq: 2,
              role: 'assistant',
              text: REFUSAL,
              refused: true,
              question_seq: 1,
              escalation: escalation('failed'),
            },
          ] as unknown as SessionMessage[]
        }
        documents={new Map()}
        onSelect={() => undefined}
      />,
    )

    // A failed deep pass returns the first refusal as its answer: the fold would be the
    // same sentence a second time, which is not a second fact.
    expect(screen.getAllByText(REFUSAL)).toHaveLength(1)
  })
})

describe('LiveAnswer and a turn joined after a reload', () => {
  it('folds the refusal it only learns from the answer', () => {
    // The replay hands the hand-off step over before any text, so the streamed fold is
    // empty: the refusal lives on the answer the journal wrote.
    showLive(liveAnswer(DEEP_ANSWER))

    expect(screen.getByText(REFUSAL)).toBeVisible()
    expect(screen.getByText(DEEP_ANSWER)).toBeVisible()
  })

  it('offers no retry for a turn it did not ask', async () => {
    vi.useFakeTimers()
    const onRetry = vi.fn()
    showLive(
      liveTurn({
        request: null,
        steps: [{ step: 1, kind: 'generate', query: '', hits: [], durationMs: 0 }],
      }),
      { onAsk: () => undefined, onRetry },
    )
    // The list appears on a timer of its own, so the silence clock only starts after it.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(31_000)
    })

    // The journal keeps the question, not the `k`, documents and escalation it was asked
    // with: a rebuilt retry answers 409 while the turn still runs and the join never comes
    // back. Nothing is lost by leaving the button out - the answer is still on its way.
    expect(screen.getByText('Модель не отвечает')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Повторить' })).not.toBeInTheDocument()
    expect(onRetry).not.toHaveBeenCalled()
  })

  it('offers the retry of a turn this screen asked with its own request', async () => {
    vi.useFakeTimers()
    const onRetry = vi.fn()
    showLive(
      liveTurn({ steps: [{ step: 1, kind: 'generate', query: '', hits: [], durationMs: 0 }] }),
      { onAsk: () => undefined, onRetry },
    )
    // The list appears on a timer of its own, so the silence clock only starts after it.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(31_000)
    })

    await act(async () => {
      screen.getByRole('button', { name: 'Повторить' }).click()
    })
    expect(onRetry).toHaveBeenCalledTimes(1)
  })
})

describe('LiveAnswer renders the answer the server laid out', () => {
  it('draws the body that arrived, not a second reading of the log', () => {
    // The log carries the id and the body is what the server decided to show. Reading the
    // log again while the turn is live drew a source the journal record would not have:
    // one turn, two layouts, depending on whether the page had been reloaded.
    const chunk = '3f9c1d2e7b6a4c50'
    const citation: Citation = {
      document_id: 'doc-1',
      chunk_id: chunk,
      claim: 'Срок аренды 3 года.',
      document_title: 'Договор аренды',
      file_label: 'договор.pdf',
      page_count: 5,
      page_from: 5,
      page_to: 5,
      snippet: 'срок аренды 3 года',
      snippet_plain: 'срок аренды 3 года',
      source: 'upload:договор.pdf',
      block_ids: [],
      evidence_empty: false,
      evidence_spans: [],
      evidence_terms: [],
      evidence_trivial: false,
      highlight_terms: [],
    }
    showLive(
      liveTurn({
        text: `Срок аренды 3 года [${chunk}].`,
        phase: 'done',
        messageSeq: 5,
        questionSeq: 2,
        answer: {
          namespace: 'default',
          session: 's1',
          message_seq: 5,
          question_seq: 2,
          answer: {
            text: `Срок аренды 3 года [${chunk}].`,
            body: [{ kind: 'text', number: 0, text: 'Срок аренды 3 года.' }],
            citations: [citation],
            grounding: 'answerer',
            steps: [],
            fragments_cut: false,
            truncated: false,
            decision: '',
            clarify_options: [],
            ticket_id: '',
            ticket_number: '',
            ticket_email_to: '',
            ticket_email_subject: '',
          },
        },
      }),
    )

    expect(screen.getByText('Срок аренды 3 года.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Открыть источник 1' })).not.toBeInTheDocument()
  })
})

describe('LiveAnswer announcements', () => {
  it('announces the stage and the answer once, through one live region', async () => {
    vi.useFakeTimers()
    const turn = liveTurn({
      steps: [{ step: 1, kind: 'generate', query: '', hits: [], durationMs: 0 }],
    })
    const { rerender } = showLive(turn)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })

    // The list itself is aria-hidden: the stage has to reach a reader through the turn's
    // own region, and a second region narrating every frame would double every sentence.
    const regions = screen.getAllByRole('status')
    expect(regions).toHaveLength(1)
    expect(regions[0]).toHaveTextContent('Пишу ответ')

    // Ticks of the clock are not news: the same stage, still one region, still one sentence.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(screen.getAllByRole('status')).toHaveLength(1)
    expect(screen.getByRole('status')).toHaveTextContent('Пишу ответ')

    rerender(
      <LiveAnswer
        turn={liveAnswer(DEEP_ANSWER)}
        documents={new Map()}
        onSelect={() => undefined}
      />,
    )
    expect(screen.getAllByRole('status')).toHaveLength(1)
    expect(screen.getByRole('status')).toHaveTextContent('Ответ готов.')
  })
})

describe('stopped turn layout consistency', () => {
  it('groups question and notice with mb-3 and separates turns with mb-8 in ChatMessages', () => {
    const common = {
      body: [],
      citations: [],
      grounding: 'answerer' as const,
      steps: [],
      fragments_cut: false,
      truncated: false,
      ts: '',
    }
    const { container } = render(
      <ChatMessages
        messages={
          [
            { ...common, seq: 1, role: 'user', text: 'Первый вопрос' },
            { ...common, seq: 2, role: 'assistant', text: 'Первый ответ', question_seq: 1 },
            { ...common, seq: 3, role: 'user', text: 'Второй вопрос' },
            {
              ...common,
              seq: 4,
              role: 'assistant',
              text: '',
              question_seq: 3,
              attrs: { error: 'Cancelled', 'ocrrag.question_seq': '3' },
            },
          ] as unknown as SessionMessage[]
        }
        documents={new Map()}
        onSelect={() => undefined}
      />,
    )

    const items = container.querySelectorAll('ol > li')
    expect(items[0]).toHaveClass('mb-3')
    expect(items[1]).toHaveClass('mb-8')
    expect(items[2]).toHaveClass('mb-3')
    expect(items[3]?.className).not.toMatch(/\bmb-/)
  })

  it('omits partial text and keeps sr-only status outside space-y-3 when LiveAnswer is stopped', () => {
    const { container } = showLive(
      liveTurn({
        query: 'сколько стоит килограмм сыра',
        text: 'Частичный ответ',
        firstRefusal: 'Первый проход не нашёл.',
        phase: 'stopped',
      }),
    )

    expect(screen.getByText('сколько стоит килограмм сыра')).toBeVisible()
    expect(screen.getByText('Ответ остановлен')).toBeVisible()
    expect(screen.queryByText('Частичный ответ')).not.toBeInTheDocument()
    expect(screen.queryByText('Первый проход не нашёл.')).not.toBeInTheDocument()

    const spaced = container.querySelector('.space-y-3')
    expect(spaced).not.toBeNull()
    expect(spaced?.lastElementChild).toBe(
      screen.getByText('Ответ остановлен').closest('[role="status"]'),
    )
  })
})
