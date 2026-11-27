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
    const announced = vi.fn()
    render(
      <LiveSteps steps={[step()]} phase="streaming" startedAt={startedAt} onAnnounce={announced} />,
    )
    await waitOutDelay()
    // The list is aria-hidden; the stage reaches a reader through the turn's one live
    // region, which the words are handed to (a region that appears already carrying its
    // text is never announced).
    expect(screen.getAllByText('Ищу в документах')).toHaveLength(1)
    expect(announced).toHaveBeenLastCalledWith('Ищу в документах')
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
    expect(screen.getAllByText('Пишу ответ')).toHaveLength(1)
  })

  it('keeps a stage a plugin named that this build does not know', async () => {
    // A plugin reports its own moves; the reader must still see that the turn did something
    // and how much it found, rather than a list that silently ends at the first stage.
    vi.useFakeTimers()
    render(
      <LiveSteps
        steps={[
          step({ hits: [{ chunk_id: 'a' }] as LiveStep['hits'] }),
          step({ step: 2, kind: 'summarize', hits: [{ chunk_id: 'b' }] as LiveStep['hits'] }),
        ]}
        phase="streaming"
        startedAt={startedAt}
      />,
    )
    await waitOutDelay()
    expect(screen.getAllByText('Работаю над ответом').length).toBeGreaterThan(0)
  })

  it('leaves a finished turn to the answer and its citations', () => {
    const { container } = render(<LiveSteps steps={[]} phase="done" startedAt={startedAt} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('shows the second pass instead of the first one after the hand-off', async () => {
    vi.useFakeTimers()
    const announced = vi.fn()
    // A turn the screen joined: the deep pass began before this screen did, and the clock
    // has to count from there - from zero it would claim the wait just started.
    const handedOverAt = Date.now() - 42_000
    render(
      <LiveSteps
        steps={[
          step({ query: 'оплата' }),
          step({ step: 2, kind: 'generate' }),
          step({ step: 3, kind: 'escalate', query: 'сроки оплаты' }),
          step({ step: 4, kind: 'tool_search', query: 'отсрочка' }),
        ]}
        phase="streaming"
        startedAt={startedAt}
        deepStartedAt={handedOverAt}
        onAnnounce={announced}
      />,
    )
    await waitOutDelay()

    expect(screen.getByText('Глубокий поиск')).toBeInTheDocument()
    // The clock counts from the hand-off the journal remembered, so a reloaded deep pass
    // says how long the deeper answerer has been working, not how long this screen.
    expect(screen.getByText('42 с')).toBeInTheDocument()
    // The first pass refused: its stages are finished news, and the list below is the
    // deep pass's own — the stage only it reported is the one that proves it.
    expect(screen.getByText('Уточняю запрос')).toBeInTheDocument()
    expect(announced).toHaveBeenLastCalledWith('Глубокий поиск. Уточняю запрос')
  })

  it('says the model stopped answering, with the way out beside it', async () => {
    vi.useFakeTimers()
    const onRetry = vi.fn()
    const announced = vi.fn()
    render(
      <LiveSteps
        steps={[step({ step: 2, kind: 'generate' })]}
        phase="streaming"
        startedAt={startedAt}
        lastEventAt={Date.now()}
        onAnnounce={announced}
        onRetry={onRetry}
      />,
    )
    await waitOutDelay()
    expect(screen.getAllByText('Пишу ответ').length).toBeGreaterThan(0)

    // Silence is measured from the last event, not from the start of the turn.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(31_000)
    })
    expect(screen.getByText('Модель не отвечает')).toBeInTheDocument()
    expect(announced).toHaveBeenLastCalledWith('Модель не отвечает. Вопрос можно повторить.')
    // The stage list claims progress the turn is not making, so it leaves with the state.
    expect(screen.queryAllByText('Пишу ответ')).toHaveLength(0)
    await act(async () => {
      screen.getByRole('button', { name: 'Повторить' }).click()
    })
    expect(onRetry).toHaveBeenCalledTimes(1)
  })
})
