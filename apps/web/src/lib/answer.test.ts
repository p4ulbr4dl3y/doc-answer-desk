import { describe, expect, it } from 'vitest'

import { answerAsText, cleanSnippet, parseAnswer, piecesText } from './answer'

const CITATIONS = [
  { chunk_id: '4766b8ab3a1fc81b' },
  { chunk_id: 'abf02d3a5f0bc700' },
  { chunk_id: '61a43cdd1f1307a2' },
]

// Verbatim output of the plain answerer on a real corpus question.
const ANSWER = `(обрезано) [4766b8ab3a1fc81b] — опасный наклон ствола (более 45°), наличие сухих ветвей, усыхание, механические повреждения, гнили, наличие дупел.
[abf02d3a5f0bc700] — Клен, Липа, Береза; структурные изъяны: опасный наклон ствола (более 45°), наличие сухих ветвей, усыхание, механические повреждения, гнили, дупло в стволе.
[61a43cdd1f1307a2] — Структурные изъяны: усыхающее с наличием гнилей, опасный наклон, наличие гнили.
[д92dc991cbbaaff7] — Структурные изъяны аварийных деревьев: опасный наклон, слом ствола.

Выявлены следующие структурные изъяны: опасный наклон, слом ствола, усыхание с гнилями.`

describe('parseAnswer', () => {
  it('separates the answer from the evidence it was built on', () => {
    const parsed = parseAnswer(ANSWER, CITATIONS)
    expect(piecesText(parsed.body)).toBe(
      'Выявлены следующие структурные изъяны: опасный наклон, слом ствола, усыхание с гнилями.',
    )
    // Four quoted fragments, three of them resolvable to a citation.
    expect(parsed.evidence).toHaveLength(4)
    expect(parsed.evidence[0]?.text.startsWith('опасный наклон ствола')).toBe(true)
  })

  it('numbers evidence by citation order and drops a mangled id', () => {
    const parsed = parseAnswer(ANSWER, CITATIONS)
    expect(parsed.evidence[0]?.pieces[0]).toEqual({ cite: 1 })
    expect(parsed.evidence[2]?.pieces[0]).toEqual({ cite: 3 })
    // The fourth marker is not in the citation list: it must not become a hash in the UI.
    expect(parsed.unresolved).toBe(1)
    expect(parsed.evidence.flatMap((item) => item.text).join(' ')).not.toContain('д92dc')
  })

  it('reports a cut fragment instead of printing the marker', () => {
    const parsed = parseAnswer(ANSWER, CITATIONS)
    expect(parsed.truncated).toBe(true)
    expect(piecesText(parsed.body)).not.toContain('обрезано')
  })

  it('reads square-bracket truncation like the parenthesized one', () => {
    const parsed = parseAnswer('Срок — бессрочно [обрезано].', CITATIONS)
    expect(parsed.truncated).toBe(true)
    expect(piecesText(parsed.body)).toBe('Срок — бессрочно.')
  })

  it('keeps plain prose as the answer', () => {
    const parsed = parseAnswer('Срок оплаты - 30 дней.', [])
    expect(piecesText(parsed.body)).toBe('Срок оплаты - 30 дней.')
    expect(parsed.evidence).toEqual([])
    expect(parsed.truncated).toBe(false)
  })

  it('does not leave a double space where a citation marker stood', () => {
    expect(piecesText([{ text: 'Фрагмент ' }, { cite: 1 }, { text: ' содержит' }])).toBe(
      'Фрагмент содержит',
    )
  })

  it('drops a run of citation markers after the final sentence', () => {
    const parsed = parseAnswer(
      'Они описаны в памятках. [4766b8ab3a1fc81b], [abf02d3a5f0bc700], [61a43cdd1f1307a2], [4766b8ab3a1fc81b].',
      CITATIONS,
    )
    expect(parsed.body).toEqual([{ text: 'Они описаны в памятках.' }])
  })

  it('drops the comma and dot a removed marker leaves in the tail', () => {
    const parsed = parseAnswer(
      'Они описаны. [4766b8ab3a1fc81b], [abf02d3a5f0bc700], [61a43cdd1f1307a2], [3c20cc011f15dfbf].',
      CITATIONS,
    )
    expect(parsed.body).toEqual([{ text: 'Они описаны.' }])
    expect(parsed.unresolved).toBe(1)
  })

  it('keeps a single citation after a sentence', () => {
    const parsed = parseAnswer('Это подтверждает документ. [4766b8ab3a1fc81b]', CITATIONS)
    expect(parsed.body).toContainEqual({ cite: 1 })
  })

  it('turns an inline marker into a citation piece', () => {
    const parsed = parseAnswer('Срок - 30 дней [4766b8ab3a1fc81b].', CITATIONS)
    expect(parsed.body).toEqual([{ text: 'Срок - 30 дней ' }, { cite: 1 }, { text: '.' }])
  })

  it('does not eat a bracketed word that is not an id', () => {
    const parsed = parseAnswer('Отметка [важно] в тексте.', CITATIONS)
    expect(piecesText(parsed.body)).toContain('[важно]')
    expect(parsed.unresolved).toBe(0)
  })

  it('drops a dash that belonged to a mangled marker', () => {
    const parsed = parseAnswer('Дупло. [4766b8ab3c] — (примечание).', CITATIONS)
    expect(piecesText(parsed.body)).toBe('Дупло. (примечание).')
    expect(parsed.unresolved).toBe(1)
  })

  it('drops duplicate evidence lines', () => {
    const parsed = parseAnswer(
      '[4766b8ab3a1fc81b] — одно и то же\n[4766b8ab3a1fc81b] — одно и то же',
      CITATIONS,
    )
    expect(parsed.evidence).toHaveLength(1)
  })

  it('reads the labelled marker the answerer sometimes writes', () => {
    // Verbatim shape from a live answer: the space after the colon used to leave the
    // whole marker in the sentence.
    const parsed = parseAnswer('Оплата — 30 дней [chunk_id: 4766b8ab3a1fc81b].', CITATIONS)
    expect(parsed.body).toContainEqual({ cite: 1 })
    expect(piecesText(parsed.body)).not.toContain('chunk_id')
    expect(parsed.unresolved).toBe(0)
  })

  it('does not leave a space where the removed marker stood', () => {
    // Also verbatim: a live answer ends the sentence with a marker the index does not
    // know, and the space that separated it must not sit before the full stop.
    const parsed = parseAnswer('именуемая «Продавец» [chunk_id: 9999999999].', CITATIONS)
    expect(piecesText(parsed.body)).toBe('именуемая «Продавец».')
    expect(parsed.unresolved).toBe(1)
  })

  it('repairs the sentence when the marker led nowhere', () => {
    const parsed = parseAnswer('Срок 30 дней [9999999999].', CITATIONS)
    expect(piecesText(parsed.body)).toBe('Срок 30 дней.')
    expect(parsed.unresolved).toBe(1)
  })

  it('reads a source marker and a labelled evidence line', () => {
    const parsed = parseAnswer('[source=abf02d3a5f0bc700] — срок 30 дней', CITATIONS)
    expect(parsed.evidence[0]?.pieces[0]).toEqual({ cite: 2 })
    expect(parsed.unresolved).toBe(0)
  })

  it('does not eat an id that merely starts with the word chunk', () => {
    const parsed = parseAnswer('Срок [chunk-1].', [{ chunk_id: 'chunk-1' }])
    expect(parsed.body).toContainEqual({ cite: 1 })
    expect(parsed.unresolved).toBe(0)
  })

  it('calls a chunk a fragment, in the reader vocabulary', () => {
    const parsed = parseAnswer('Чанк [4766b8ab3a1fc81b] содержит срок оплаты.', CITATIONS)
    const text = piecesText(parsed.body)
    expect(text).toContain('Фрагмент')
    expect(text).not.toMatch(/чанк/i)
    expect(parsed.body).toContainEqual({ cite: 1 })
  })

  it('declines the word the way a person would', () => {
    const parsed = parseAnswer('В чанке 2 указан срок.', CITATIONS)
    expect(piecesText(parsed.body)).toBe('В фрагменте 2 указан срок.')
  })

  it('renders OCR corner brackets as Russian quotes', () => {
    const parsed = parseAnswer(
      'Крылова Кристина Андреевна, именуемая в дальнейшем 《Покупатель》, заключила договор.',
      [],
    )
    expect(piecesText(parsed.body)).toBe(
      'Крылова Кристина Андреевна, именуемая в дальнейшем «Покупатель», заключила договор.',
    )
  })
})

describe('cleanSnippet', () => {
  it('drops a line that is only an asterisk', () => {
    expect(cleanSnippet('Телефон 8 (848) 622-40-51\n*')).toBe('Телефон 8 (848) 622-40-51')
  })

  it('removes markdown emphasis but keeps the words', () => {
    expect(cleanSnippet('**ЗАКЛЮЧЕНИЕ:** рубка')).toBe('ЗАКЛЮЧЕНИЕ: рубка')
  })

  it('turns table markup into the text it held', () => {
    expect(cleanSnippet('ЛИЦЕНЗИЯ\n<table><tr><td>№</td><td>2063</td></tr></table>')).toBe(
      'ЛИЦЕНЗИЯ\n№ 2063',
    )
  })

  it('drops escaped brackets and punctuation-only OCR lines', () => {
    expect(cleanSnippet('\\(<\\)\nЛИЦЕНЗИЯ\n\\(<\\)')).toBe('ЛИЦЕНЗИЯ')
  })

  it('collapses a line OCR read twice in a row', () => {
    expect(cleanSnippet('antidepressiva\nantidepressiva\nФедеральная служба')).toBe(
      'antidepressiva\nФедеральная служба',
    )
  })

  it('removes a truncation marker from the quote', () => {
    expect(cleanSnippet('Срок — бессрочно [обрезано]')).toBe('Срок — бессрочно')
  })

  it('renders OCR corner brackets as Russian quotes', () => {
    expect(cleanSnippet('именуемая в дальнейшем 《Покупатель》, с другой стороны')).toBe(
      'именуемая в дальнейшем «Покупатель», с другой стороны',
    )
  })
})

describe('answerAsText', () => {
  it('appends numbered sources for the clipboard', () => {
    const parsed = parseAnswer('Ответ.', [])
    expect(answerAsText(parsed, ['Экология · № 1-26, стр. 2'])).toBe(
      'Ответ.\n\nИсточники:\n1. Экология · № 1-26, стр. 2',
    )
  })
})
