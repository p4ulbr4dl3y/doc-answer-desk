// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { SessionMessage } from '@/api/types'

import { ChatMessages } from './Chat'

function messages(questionSeq: number | undefined): SessionMessage[] {
  const common = {
    body: [],
    citations: [],
    grounding: 'answerer' as const,
    steps: [],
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
  ] as SessionMessage[]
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
  const common = { body: [], citations: [], grounding: 'answerer' as const, steps: [], ts: '' }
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
  ] as SessionMessage[]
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
    const common = { body: [], citations: [], grounding: 'answerer' as const, steps: [], ts: '' }
    render(
      <ChatMessages
        messages={[{ ...common, seq: 1, role: 'user', text: 'Первый вопрос' }] as SessionMessage[]}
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
