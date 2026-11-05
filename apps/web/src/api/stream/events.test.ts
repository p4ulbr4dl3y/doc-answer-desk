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

  it('drops a step whose kind is closed out', () => {
    // A kind is a closed set: an unknown word is a new stage the screen cannot draw.
    expect(toEvent(frame('step', { step: 1, kind: 'summarize' }))).toBeNull()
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
    const response = { answer: { text: 'Оплата 30 дней', citations: [] }, namespace: 'n' }
    expect(toEvent(frame('answer', response))).toEqual({ type: 'answer', response })
  })

  it('ignores an event it does not know', () => {
    expect(toEvent(frame('heartbeat', { at: 1 }))).toBeNull()
  })
})
