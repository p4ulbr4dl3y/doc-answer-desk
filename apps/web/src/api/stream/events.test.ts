import { describe, expect, it } from 'vitest'

import { toEvent } from './events'
import type { RawEvent } from './parse'

function frame(event: string, data: unknown): RawEvent {
  return { event, data: typeof data === 'string' ? data : JSON.stringify(data) }
}

describe('toEvent', () => {
  it('reads a step the server named', () => {
    expect(frame('step', { step: 1, kind: 'retrieve', query: 'оплата' })).toBeTruthy()
    expect(toEvent(frame('step', { step: 1, kind: 'retrieve', query: 'оплата' }))).toEqual({
      type: 'step',
      step: 1,
      kind: 'retrieve',
      query: 'оплата',
    })
  })

  it('keeps a step whose kind this build has never met', () => {
    // The kind belongs to whichever answerer answered, so an unseen one is a plugin this
    // build predates, not a broken frame. Dropping it lost the step, its query and its
    // fragments together (ADR-0077); the screen has a neutral word for the move.
    expect(toEvent(frame('step', { step: 1, kind: 'summarize' }))).toEqual({
      type: 'step',
      step: 1,
      kind: 'summarize',
      query: '',
    })
  })

  it('drops a step with no kind at all', () => {
    // Without a kind there is no move to show, and no step number to place it by.
    expect(toEvent(frame('step', { step: 1 }))).toBeNull()
    expect(toEvent(frame('step', { step: 1, kind: '' }))).toBeNull()
    expect(toEvent(frame('step', { step: 1, kind: 42 }))).toBeNull()
  })

  it('reads the hand-off to the deeper answerer as a step of its own', () => {
    // The screen splits the two passes on this kind; dropping it would glue the deep
    // pass's stages onto the first pass's, and the refusal onto the answer.
    expect(toEvent(frame('step', { step: 3, kind: 'escalate', query: 'оплата' }))).toEqual({
      type: 'step',
      step: 3,
      kind: 'escalate',
      query: 'оплата',
    })
  })

  it('drops a hits frame that carries a hit which is not a citation', () => {
    // The preview must not hand the reader a citation the journal never wrote.
    expect(
      toEvent(frame('hits', { step: 1, kind: 'retrieve', hits: [{ chunk_id: 'a' }] })),
    ).toBeNull()
  })

  it('keeps a hits frame whose citations have an id and a document', () => {
    expect(
      toEvent(
        frame('hits', {
          step: 1,
          kind: 'retrieve',
          hits: [{ chunk_id: 'a', document_id: 'doc' }],
        }),
      ),
    ).toEqual({
      type: 'hits',
      step: 1,
      kind: 'retrieve',
      query: '',
      durationMs: 0,
      hits: [{ chunk_id: 'a', document_id: 'doc' }],
    })
  })

  it('drops a delta that is not text', () => {
    expect(toEvent(frame('delta', { text: 42 }))).toBeNull()
  })

  it('drops an answer without its text or with a body that is not JSON', () => {
    expect(toEvent(frame('answer', { answer: { citations: [] } }))).toBeNull()
    expect(toEvent(frame('answer', '{not json'))).toBeNull()
  })

  it('keeps the whole answer, because it is the truth of the turn', () => {
    const response = {
      answer: { text: 'Оплата 30 дней', citations: [] },
      namespace: 'n',
      message_seq: 7,
      question_seq: 2,
    }
    expect(toEvent(frame('answer', response))).toEqual({ type: 'answer', response })
  })

  it('normalizes an older answer that omits citations and rejects a non-array', () => {
    expect(toEvent(frame('answer', { answer: { text: 'Ответ' } }))).toEqual({
      type: 'answer',
      response: { answer: { text: 'Ответ', citations: [] } },
    })
    expect(toEvent(frame('answer', { answer: { text: 'Ответ', citations: 'bad' } }))).toBeNull()
  })

  it('ignores an event it does not know', () => {
    expect(toEvent(frame('heartbeat', { at: 1 }))).toBeNull()
  })
})
