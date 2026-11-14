import { describe, expect, it } from 'vitest'

import {
  legacySnippet,
  snippetText,
  stripLeadingName,
  tidyPassage,
  withoutTableRows,
} from './snippet'

/** What the server sends for a fragment: plain text, a row per line, cells divided. */
const ROW = 'Долг\u00a0·\u00a0307\u00a0·\u00a0269'

describe('tidyPassage', () => {
  it('keeps a line the server sent as a line', () => {
    expect(tidyPassage(`${ROW}\nРезерв\u00a0·\u00a012\u00a0·\u00a09`)).toBe(
      `${ROW}\nРезерв\u00a0·\u00a012\u00a0·\u00a09`,
    )
  })

  it('does not re-wrap what the server joined: a line is a line', () => {
    // `plain_text` in the core already joined the column wrap; joining again would weld a
    // table row to the heading above it.
    expect(tidyPassage('Срок — бессрочно, оплата — по счёту\nОплата — по счёту')).toBe(
      'Срок — бессрочно, оплата — по счёту\nОплата — по счёту',
    )
  })

  it('collapses a line OCR read twice in a row', () => {
    expect(tidyPassage('antidepressiva\nantidepressiva\nФедеральная служба')).toBe(
      'antidepressiva\nФедеральная служба',
    )
  })

  it('drops the marks that are not text', () => {
    expect(tidyPassage('**ЗАКЛЮЧЕНИЕ:** рубка')).toBe('ЗАКЛЮЧЕНИЕ: рубка')
    expect(tidyPassage('\\(<\\)\nЛИЦЕНЗИЯ\n\\(<\\)')).toBe('ЛИЦЕНЗИЯ')
  })

  it('drops a line that is only punctuation', () => {
    expect(tidyPassage('Телефон 8 (848) 622-40-51\n*')).toBe('Телефон 8 (848) 622-40-51')
  })

  it('renders OCR corner brackets as Russian quotes', () => {
    expect(tidyPassage('именуемая в дальнейшем 《Покупатель》, с другой стороны')).toBe(
      'именуемая в дальнейшем «Покупатель», с другой стороны',
    )
  })

  it('decodes the entities OCR writes', () => {
    expect(tidyPassage('53.38 &amp; 49.48&nbsp;A')).toBe('53.38 & 49.48 A')
  })

  it('keeps the cells of a row apart', () => {
    // The divider is the server's: a client that re-derived it from markup got three
    // numbers welded into one. Here it only has to survive.
    expect(tidyPassage(ROW)).toBe(ROW)
  })
})

describe('legacySnippet', () => {
  // Only a fragment recorded before the server sent plain text takes this path. It is the
  // one place in the client that still knows what `<tr>` means, and it exists to be deleted.
  it('reads a fragment that still carries table markup', () => {
    expect(legacySnippet('<table><tr><td>Долг</td><td>307</td></tr></table>')).toBe('Долг 307')
  })

  it('removes a truncation marker from the quote', () => {
    expect(legacySnippet('Срок — бессрочно [обрезано]')).toBe('Срок — бессрочно')
  })

  it('turns a break of the layout into a line', () => {
    expect(legacySnippet('Срок — бессрочно<br/>Оплата — по счёту')).toBe(
      'Срок — бессрочно Оплата — по счёту',
    )
  })
})

describe('snippetText', () => {
  it('prints the plain field the server filled', () => {
    expect(snippetText('Долг · 307', 'Долг\u00a0·\u00a0307')).toBe('Долг\u00a0·\u00a0307…')
  })

  it('does not add an ellipsis to a passage that ends a sentence', () => {
    expect(snippetText('Долг 307.', 'Долг 307.')).toBe('Долг 307.')
  })

  it('falls back to the markup field for an old dialogue', () => {
    expect(snippetText('<tr><td>Долг</td></tr>')).toBe('Долг…')
  })
})

describe('stripLeadingName', () => {
  it('drops the document name that opens its own page', () => {
    expect(
      stripLeadingName(
        'КОНСТИТУЦИЯ РОССИЙСКОЙ ФЕДЕРАЦИИ Мы, многонациональный народ',
        'Конституция Российской Федерации',
      ),
    ).toBe('Мы, многонациональный народ')
  })

  it('keeps a passage that only mentions the name', () => {
    const text = 'Статья 15. Конституция Российской Федерации имеет высшую силу'
    expect(stripLeadingName(text, 'Конституция Российской Федерации')).toBe(text)
  })

  it('does not strip a passage down to nothing', () => {
    expect(stripLeadingName('КОНСТИТУЦИЯ', 'КОНСТИТУЦИЯ')).toBe('КОНСТИТУЦИЯ')
  })
})

describe('withoutTableRows', () => {
  it('takes the rows out and keeps what the text alone can say', () => {
    const mixed =
      'Арендная плата по договору\n' +
      '| Период\u00a0·\u00a0Сумма\n' +
      '| Январь\u00a0·\u00a096 400\n' +
      'Оплата вносится до 5-го числа'
    expect(withoutTableRows(mixed)).toBe(
      'Арендная плата по договору\nОплата вносится до 5-го числа',
    )
  })

  it('finds the row by its mark, not by counting dividers', () => {
    // A cell may contain `·` of its own; a line is a row because it opens with the mark
    // (ADR-0098), and nothing else in it can change that.
    expect(withoutTableRows('| А\u00a0·\u00a0Б\u00a0·\u00a0В')).toBe('')
  })

  it('returns the prose unchanged when there is no table in it', () => {
    expect(withoutTableRows('Просто абзац')).toBe('Просто абзац')
  })
})
