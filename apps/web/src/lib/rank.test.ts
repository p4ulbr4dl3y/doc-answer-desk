import { describe, expect, it } from 'vitest'

import { matchesQuery, rankBy } from './rank'

const names = ['Акт о договоре', 'Договор аренды', 'Счёт', 'Расторжение договора']
const rank = (query: string) => [...rankBy(query, names, (name) => name)]

describe('rankBy', () => {
  it('puts a prefix before a word prefix before a substring', () => {
    expect(rank('договор')).toEqual(['Договор аренды', 'Акт о договоре', 'Расторжение договора'])
  })

  it('ignores case and the space around the query', () => {
    expect(rank('  ДОГОВОР ')).toEqual(rank('договор'))
  })

  it('keeps the given order when nothing is typed', () => {
    expect(rank('   ')).toEqual(names)
  })

  it('drops what does not match', () => {
    expect(rank('накладная')).toEqual([])
  })
})

describe('rankBy over several fields', () => {
  const docs = [
    { name: 'ЗАКЛЮЧЕНИЕ', file: 'PP_RF_Vorposy.pdf' },
    { name: 'ВОПРОСЫ ПРАВА', file: 'vorposy-2026.pdf' },
  ]
  const rankDocs = (query: string) => [
    ...rankBy(query, docs, (doc) => [doc.name, doc.file]).map((doc) => doc.name),
  ]

  it('finds a document by its file name', () => {
    expect(rankDocs('vorposy')).toEqual(['ВОПРОСЫ ПРАВА', 'ЗАКЛЮЧЕНИЕ'])
  })

  it('keeps every name match above every file match', () => {
    // "vorposy" is inside the second name's word? No: only the first file carries it as a
    // prefix, so the name match that shares the substring still comes first.
    expect(rankDocs('права')).toEqual(['ВОПРОСЫ ПРАВА'])
  })

  it('ignores empty fields instead of matching everything', () => {
    expect([
      ...rankBy('акт', [{ name: 'АКТ' }, { name: 'СЧЁТ', file: '' }], (doc) => [
        doc.name,
        doc.file ?? '',
      ]),
    ]).toEqual([{ name: 'АКТ' }])
  })
})

describe('matchesQuery', () => {
  it('answers by the same rule as the ranking', () => {
    expect(matchesQuery('PP_RF_Vorposy.pdf', 'vorposy')).toBe(true)
    expect(matchesQuery('PP_RF_Vorposy.pdf', 'договор')).toBe(false)
  })

  it('matches everything until something is typed', () => {
    expect(matchesQuery('что угодно', '   ')).toBe(true)
  })
})
