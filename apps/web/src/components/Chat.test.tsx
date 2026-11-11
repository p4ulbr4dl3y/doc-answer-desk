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
