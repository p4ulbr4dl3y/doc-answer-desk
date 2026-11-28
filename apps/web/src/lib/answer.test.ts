import { describe, expect, it } from 'vitest'

import { answerAsText, layoutAnswer, piecesText, plainAnswer } from './answer'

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

  it('does not double the sentence mark written on both sides of a drawn number', () => {
    // The model ends the sentence before the marker and repeats the mark after it:
    // «…Компании. [1]. Дополнительно…». The right-hand copy goes; a lone trailing mark
    // goes together with its piece instead of printing as a dot on its own line.
    const parsed = layoutAnswer(
      [
        { kind: 'text', text: 'Условия согласованы внутри Компании. ' },
        { kind: 'citation', number: 1 },
        { kind: 'text', text: '. Дополнительно ничего не нужно.' },
        { kind: 'citation', number: 2 },
        { kind: 'text', text: '.' },
      ],
      CITATIONS,
    )
    expect(parsed.body).toEqual([
      { text: 'Условия согласованы внутри Компании. ' },
      { cite: 1 },
      { text: ' Дополнительно ничего не нужно.' },
      { cite: 2 },
    ])
    expect(piecesText(parsed.body)).toBe(
      'Условия согласованы внутри Компании. Дополнительно ничего не нужно.',
    )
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

describe('plainAnswer', () => {
  it('renders streaming prose as trimmed text pieces', () => {
    const parsed = plainAnswer('  《Продавец》 **обязан** поставить товар.  ')
    expect(parsed.body).toEqual([{ text: '«Продавец» обязан поставить товар.' }])
    expect(parsed.unresolved).toBe(0)
  })

  it('returns an empty body for blank streaming text', () => {
    expect(plainAnswer('   ').body).toEqual([])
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
