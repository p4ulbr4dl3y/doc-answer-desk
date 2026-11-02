import { describe, expect, it } from 'vitest'

import { rankBy } from './rank'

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
