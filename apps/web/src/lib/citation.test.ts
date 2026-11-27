import { describe, expect, it } from 'vitest'

import type { Citation } from '@/api/types'

import { citationKey, citationPath, citationUrl } from './citation'

const citation: Citation = {
  block_ids: [],
  chunk_id: 'chunk-1',
  claim: '',
  document_title: 'Договор',
  file_label: 'dogovor.pdf',
  page_count: 3,
  document_id: 'doc-1',
  page_from: 0,
  page_to: 2,
  snippet: 'Оплата в течение 30 дней.',
  snippet_plain: 'Оплата в течение 30 дней.',
  source: 'договор',
  evidence_empty: false,
  evidence_spans: [],
  evidence_terms: [],
  evidence_trivial: false,
  highlight_terms: [],
}

describe('citationPath', () => {
  it('opens the document on the cited pages', () => {
    expect(citationPath(citation)).toBe('/corpus/doc-1?page_from=0&page_to=2')
  })

  it('lands on the blocks the citation was built from', () => {
    expect(citationPath({ ...citation, block_ids: ['b1', 'b2'] })).toBe(
      '/corpus/doc-1?page_from=0&page_to=2&blocks=b1%2Cb2',
    )
  })

  it('escapes an id that is not a bare path segment', () => {
    expect(citationPath({ ...citation, document_id: 'a/b c' })).toBe(
      '/corpus/a%2Fb%20c?page_from=0&page_to=2',
    )
  })
})

describe('citationUrl', () => {
  it('becomes an address a person can paste into an email', () => {
    expect(citationUrl(citation)).toBe('/corpus/doc-1?page_from=0&page_to=2')
  })

  it("carries no origin: a pasted link opens on the reader's own server", () => {
    expect(citationUrl(citation)).not.toContain('//')
  })
})

describe('citationKey', () => {
  it('includes document id, page range, and chunk id', () => {
    expect(citationKey(citation)).toBe('doc-1:0:2:chunk-1')
  })

  it('distinguishes two citations on the same page of the same document', () => {
    const first = { ...citation, page_from: 1, page_to: 1, chunk_id: 'chunk-a' }
    const second = { ...citation, page_from: 1, page_to: 1, chunk_id: 'chunk-b' }
    expect(citationKey(first)).toBe('doc-1:1:1:chunk-a')
    expect(citationKey(second)).toBe('doc-1:1:1:chunk-b')
    expect(citationKey(first)).not.toBe(citationKey(second))
  })

  it('falls back to page range when chunk id is empty', () => {
    expect(citationKey({ ...citation, chunk_id: '' })).toBe('doc-1:0:2')
  })
})
