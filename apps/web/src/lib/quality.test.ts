import { describe, expect, it } from 'vitest'

import { isRuling, regulationName, ticketNumberLabel, ticketsLabel } from './quality'

describe('the Quality Service words', () => {
  it('signs a ticket number once, whatever the server sent', () => {
    expect(ticketNumberLabel('СК-0003')).toBe('№СК-0003')
    // A number that already carries the sign is not signed twice; the desk shows the
    // stored `number`, and the seeded demo store was written by an older build.
    expect(ticketNumberLabel('№СК-0003')).toBe('№СК-0003')
    expect(ticketNumberLabel('  ')).toBe('')
  })

  it('names the regulation and not the ruling that explains it', () => {
    expect(regulationName('Проектная деятельность Дирекции ИБ.docx — Разъяснение №СК-0002')).toBe(
      'Проектная деятельность Дирекции ИБ.docx',
    )
  })

  it('keeps a dash that belongs to the regulation name', () => {
    // A regulation may carry a dash of its own; only a «Разъяснение» after the last dash is
    // the ingest's tail, and cutting on the dash alone renamed this document.
    const name = 'Положение о закупках — приложение 2'
    expect(regulationName(name)).toBe(name)
    expect(regulationName('Положение — Разъяснение №СК-0009')).toBe('Положение')
  })

  it('counts tickets in the reader’s language', () => {
    expect(ticketsLabel(1)).toBe('1 обращение')
    expect(ticketsLabel(3)).toBe('3 обращения')
    expect(ticketsLabel(11)).toBe('11 обращений')
  })

  it('tells a published ruling from the regulations it points at', () => {
    expect(isRuling({ attrs: { kind: 'quality_ruling' } })).toBe(true)
    expect(isRuling({ attrs: { kind: 'regulation' } })).toBe(false)
    expect(isRuling({})).toBe(false)
  })
})
