import { describe, expect, it } from 'vitest'

import { answerAsText, layoutAnswer, legacyAnswer, piecesText } from './answer'

const CITATIONS = [{ chunk_id: '4766b8ab3a1fc81b' }, { chunk_id: 'abf02d3a5f0bc700' }]

describe('layoutAnswer', () => {
  /**
   * The server decided which markers were real (ADR-0078); the screen only renders. These
   * tests are about rendering, so they are short on purpose: the interesting rules — which
   * marker resolves, what a claim is, where truncation is recorded — are tested where they
   * live, in `packages/lib-answer` and the answerer conformance suite.
   */
  it('prints prose and numbers in the order the server laid them out', () => {
    const parsed = layoutAnswer(
      [
        { kind: 'text', text: 'Аренда стоит сто рублей ' },
        { kind: 'citation', number: 1 },
        { kind: 'text', text: ', и это в договоре ' },
        { kind: 'citation', number: 2 },
        { kind: 'text', text: '.' },
      ],
      CITATIONS,
    )
    expect(parsed.body).toEqual([
      { text: 'Аренда стоит сто рублей ' },
      { cite: 1 },
      { text: ', и это в договоре ' },
      { cite: 2 },
      { text: '.' },
    ])
    expect(parsed.unresolved).toBe(0)
  })

  it('does not draw a number the reader has no citation for', () => {
    const parsed = layoutAnswer(
      [
        { kind: 'text', text: 'Ответ ' },
        { kind: 'citation', number: 7 },
      ],
      CITATIONS,
    )
    // The number is gone and the prose keeps no trailing space: it is now the last piece.
    expect(parsed.body).toEqual([{ text: 'Ответ' }])
    expect(parsed.unresolved).toBe(1)
  })

  it('does not double the punctuation of a number it cannot draw', () => {
    // `max_citations` can trim the tuple the screen received while the body still names a
    // number: the number is not drawn, and the sentence its full stop belonged to stays.
    const parsed = layoutAnswer(
      [
        { kind: 'text', text: 'Срок аренды 3 года г.' },
        { kind: 'citation', number: 2 },
        { kind: 'text', text: '.' },
      ],
      CITATIONS.slice(0, 1),
    )
    expect(piecesText(parsed.body)).toBe('Срок аренды 3 года г.')
    expect(parsed.unresolved).toBe(1)
  })

  it('shows the corner brackets OCR keeps as Russian quotes', () => {
    const parsed = layoutAnswer([{ kind: 'text', text: '《Продавец》 обязан' }], CITATIONS)
    expect(piecesText(parsed.body)).toBe('«Продавец» обязан')
  })

  it('drops markdown emphasis the model slipped into prose', () => {
    const parsed = layoutAnswer([{ kind: 'text', text: 'это **важно** и всё' }], CITATIONS)
    expect(piecesText(parsed.body)).toBe('это важно и всё')
  })
})

describe('legacyAnswer', () => {
  /**
   * One compatibility branch, for dialogues recorded before the server laid the answer out.
   * It is the only place in the client that still understands a `[chunk_id]` marker.
   */
  it('keeps the markers the server resolved and drops the ones it did not', () => {
    const parsed = legacyAnswer('Первое [4766b8ab3a1fc81b]. Второе [deadbeef12].', CITATIONS)
    expect(parsed.body).toEqual([{ text: 'Первое ' }, { cite: 1 }, { text: '. Второе.' }])
    expect(parsed.unresolved).toBe(1)
  })

  it('prints a dialogue with no markers as plain prose', () => {
    expect(piecesText(legacyAnswer('Просто ответ.', CITATIONS).body)).toBe('Просто ответ.')
  })

  it('does not double the full stop a dropped marker stood between', () => {
    // The model wrote an id nobody can open between the sentence and its full stop. The
    // marker goes, and the sentence ends once — «2024 г..» is a typo this screen made.
    const parsed = legacyAnswer('Срок аренды 3 года г.[deadbeef12].', [])
    expect(piecesText(parsed.body)).toBe('Срок аренды 3 года г.')
    expect(parsed.unresolved).toBe(1)
  })

  it('does not touch a mark that only opens the next sentence', () => {
    // «…г.[hash]. Далее» loses the marker and keeps both marks: one ends, one starts.
    const parsed = legacyAnswer('Срок 3 года [deadbeef12]. Далее тишина.', [])
    expect(piecesText(parsed.body)).toBe('Срок 3 года. Далее тишина.')
  })
})

describe('piecesText with citations', () => {
  it('does not leave a space where the citation marker was', () => {
    // The copied answer is prose again: the marker is gone, and so is the gap it stood in.
    const parsed = layoutAnswer(
      [
        { kind: 'text', text: 'Плата вносится не позднее 5-го числа ' },
        { kind: 'citation', number: 1 },
        { kind: 'text', text: '. Плата за первый месяц — авансом.' },
      ],
      CITATIONS as never,
    )
    expect(piecesText(parsed.body)).toBe(
      'Плата вносится не позднее 5-го числа. Плата за первый месяц — авансом.',
    )
  })
})

describe('answerAsText', () => {
  it('puts the sources under the answer, numbered', () => {
    const parsed = layoutAnswer([{ kind: 'text', text: 'Ответ.' }], CITATIONS)
    expect(answerAsText(parsed, ['Договор — https://x/1'])).toBe(
      'Ответ.\n\nИсточники:\n1. Договор — https://x/1',
    )
  })

  it('adds no heading when there are no sources', () => {
    expect(answerAsText(layoutAnswer([{ kind: 'text', text: 'Ответ.' }], []), [])).toBe('Ответ.')
  })
})
