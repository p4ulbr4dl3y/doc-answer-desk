import { describe, expect, it } from 'vitest'

import { sourceAddresses, sourceNames } from './sources'

const row = (uri: string, label = uri.split('/').pop() ?? uri) => ({ uri, label })

describe('sourceAddresses', () => {
  it('prints nothing while every name is its own', () => {
    const rows = [row('contracts/a.pdf'), row('scans/b.pdf')]
    expect(sourceAddresses(rows).size).toBe(0)
  })

  it('gives the address to rows that share a name, and only to them', () => {
    const rows = [row('contracts/note.txt'), row('scans/note.txt'), row('scans/other.txt')]
    expect([...sourceAddresses(rows)]).toEqual([
      ['contracts/note.txt', 'contracts/note.txt'],
      ['scans/note.txt', 'scans/note.txt'],
    ])
  })

  it('treats one title on two files as twins', () => {
    const rows = [
      row('legal/2024/prikaz-41.pdf', 'ПРИКАЗЫВАЮ:'),
      row('legal/2024/prikaz-42.pdf', 'ПРИКАЗЫВАЮ:'),
    ]
    expect([...sourceAddresses(rows).values()]).toEqual(['…41.pdf', '…42.pdf'])
  })

  it('still names a twin whose pair the search filtered out', () => {
    const rows = [row('contracts/note.txt'), row('scans/note.txt')]
    expect([...sourceAddresses(rows, [rows[1]!])]).toEqual([['scans/note.txt', 'scans/note.txt']])
  })

  it('does not repeat an address that is already the name', () => {
    const rows = [row('note.txt'), row('scans/note.txt')]
    expect([...sourceAddresses(rows)]).toEqual([['scans/note.txt', 'scans/note.txt']])
  })
})

describe('sourceNames', () => {
  it('names a file by its last segment', () => {
    expect(sourceNames(['contracts/2024/a.pdf', 'scans/b.pdf'])).toEqual(['a.pdf', 'b.pdf'])
  })

  it('keeps the whole address where two files share a name', () => {
    expect(sourceNames(['contracts/note.txt', 'scans/note.txt', 'scans/b.pdf'])).toEqual([
      'contracts/note.txt',
      'scans/note.txt',
      'b.pdf',
    ])
  })

  it('falls back to the address when there is no file name in it', () => {
    expect(sourceNames(['contracts/'])).toEqual(['contracts/'])
  })
})
