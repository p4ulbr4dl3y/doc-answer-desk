// @vitest-environment jsdom
import { act, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { LiveStep } from '@/api/queries'

import { LiveSteps } from './LiveSteps'

const startedAt = 0

function step(overrides: Partial<LiveStep> = {}): LiveStep {
  return { step: 1, kind: 'retrieve', query: 'сроки оплаты', hits: [], durationMs: 0, ...overrides }
}

/** The list appears on a timer, so a state update has to be flushed inside `act`. */
async function waitOutDelay() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1000)
  })
}

afterEach(() => {
  vi.useRealTimers()
})

describe('LiveSteps', () => {
  it('stays out of the way of a fast turn', () => {
    vi.useFakeTimers()
    const { container } = render(<LiveSteps steps={[]} phase="streaming" startedAt={startedAt} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('names the stage that is running once the wait is real', async () => {
    vi.useFakeTimers()
    render(<LiveSteps steps={[step()]} phase="streaming" startedAt={startedAt} />)
    await waitOutDelay()
    // Once in the list, once in the single live region that announces the stage.
    expect(screen.getAllByText('Ищу в документах')).toHaveLength(2)
    expect(screen.getByRole('status')).toHaveTextContent('Ищу в документах')
  })

  it('shows only the stages the turn reported, and how much it found', async () => {
    vi.useFakeTimers()
    render(
      <LiveSteps
        steps={[
          step({ hits: [{ chunk_id: 'a' }, { chunk_id: 'b' }] as LiveStep['hits'] }),
          step({ step: 2, kind: 'generate' }),
        ]}
        phase="streaming"
        startedAt={startedAt}
      />,
    )
    await waitOutDelay()
    expect(screen.getByText(/2 фрагмента/)).toBeInTheDocument()
    expect(screen.queryByText('Отбираю фрагменты')).not.toBeInTheDocument()
    expect(screen.getAllByText('Пишу ответ')).toHaveLength(2)
  })

  it('leaves a finished turn to the answer and its citations', () => {
    const { container } = render(<LiveSteps steps={[]} phase="done" startedAt={startedAt} />)
    expect(container).toBeEmptyDOMElement()
  })
})
