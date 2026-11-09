import { describe, expect, it } from 'vitest'

import { cleanSnippet, stripLeadingName } from './snippet'

describe('cleanSnippet', () => {
  it('drops a line that is only an asterisk', () => {
    expect(cleanSnippet('Телефон 8 (848) 622-40-51\n*')).toBe('Телефон 8 (848) 622-40-51')
  })

  it('removes markdown emphasis but keeps the words', () => {
    expect(cleanSnippet('**ЗАКЛЮЧЕНИЕ:** рубка')).toBe('ЗАКЛЮЧЕНИЕ: рубка')
  })

  it('turns table markup into the text it held', () => {
    expect(cleanSnippet('ЛИЦЕНЗИЯ\n<table><tr><td>№</td><td>2063</td></tr></table>')).toBe(
      'ЛИЦЕНЗИЯ\n№\u00a0·\u00a02063',
    )
  })

  it('keeps the cells of a row apart instead of welding the numbers together', () => {
    expect(
      cleanSnippet('<table><tr><td>Долг</td><td>20417+20418</td><td>458-45818</td></tr></table>'),
    ).toBe('Долг\u00a0·\u00a020417+20418\u00a0·\u00a0458-45818')
  })

  it('gives every row of a table its own line', () => {
    expect(
      cleanSnippet(
        '<tr><td>Долг</td><td>307</td><td>269</td></tr><tr><td>Резерв</td><td>12</td><td>9</td></tr>',
      ),
    ).toBe('Долг\u00a0·\u00a0307\u00a0·\u00a0269\nРезерв\u00a0·\u00a012\u00a0·\u00a09')
  })

  it('reads a table that the fragment cut in half', () => {
    expect(cleanSnippet('10. Задолженность\n<table><tr><td>Долг</td><td>307')).toBe(
      '10. Задолженность\nДолг\u00a0·\u00a0307',
    )
  })

  it('does not open a row with the separator of an empty cell', () => {
    expect(cleanSnippet('<tr><th></th><th>31 декабря</th></tr>')).toBe('31 декабря')
  })

  it('keeps a line break inside a cell on the row it belongs to', () => {
    expect(cleanSnippet('<tr><td>из них: долг<br/>Из них:</td><td>12</td></tr>')).toBe(
      'из них: долг Из них:\u00a0·\u00a012',
    )
  })

  it('joins the lines a `<br>` broke outside a table', () => {
    expect(cleanSnippet('Срок — бессрочно<br/>Оплата — по счёту')).toBe(
      'Срок — бессрочно Оплата — по счёту',
    )
  })

  it('puts back together a word the table broke with a hyphen', () => {
    expect(cleanSnippet('<tr><th>Пояс-<br/>нения</th><th>Код</th></tr>')).toBe(
      'Пояснения\u00a0·\u00a0Код',
    )
  })

  it('reads cells whose closing tags the source dropped', () => {
    expect(cleanSnippet('<tr><td>Долг<td>307<td>269')).toBe('Долг\u00a0·\u00a0307\u00a0·\u00a0269')
  })

  it('drops escaped brackets and punctuation-only OCR lines', () => {
    expect(cleanSnippet('\\(<\\)\nЛИЦЕНЗИЯ\n\\(<\\)')).toBe('ЛИЦЕНЗИЯ')
  })

  it('collapses a line OCR read twice in a row', () => {
    expect(cleanSnippet('antidepressiva\nantidepressiva\nФедеральная служба')).toBe(
      'antidepressiva Федеральная служба',
    )
  })

  it('puts back together a paragraph the column wrapped', () => {
    expect(cleanSnippet('Срок — бессрочно,\nоплата — по счёту\nкаждый месяц')).toBe(
      'Срок — бессрочно, оплата — по счёту каждый месяц',
    )
  })

  it('rejoins a word the column broke with a hyphen', () => {
    expect(cleanSnippet('Пояс-\nнения к балансу')).toBe('Пояснения к балансу')
  })

  it('keeps a table row on its own line inside a paragraph', () => {
    expect(cleanSnippet('Таблица 1\n<tr><td>Долг</td><td>307</td><td>269</td></tr>\nВсего')).toBe(
      'Таблица 1\nДолг\u00a0·\u00a0307\u00a0·\u00a0269\nВсего',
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
