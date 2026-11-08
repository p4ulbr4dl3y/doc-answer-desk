import { describe, expect, it } from 'vitest'

import type { Citation } from '@/api/types'

import { citationPath, citationUrl } from './citation'

const citation: Citation = {
  block_ids: [],
  chunk_id: 'chunk-1',
  claim: '',
  document_title: 'Договор',
  page_count: 3,
  document_id: 'doc-1',
  page_from: 0,
  page_to: 2,
  snippet: 'Оплата в течение 30 дней.',
  source: 'договор',
}

describe('citationPath', () => {
  it('opens the document on the cited pages', () => {
    expect(citationPath(citation)).toBe('/corpus/doc-1?page_from=0&page_to=2')
  })

  it('escapes an id that is not a bare path segment', () => {
    expect(citationPath({ ...citation, document_id: 'a/b c' })).toBe(
      '/corpus/a%2Fb%20c?page_from=0&page_to=2',
    )
  })
})

describe('citationUrl', () => {
  it('becomes an address a person can paste into an email', () => {
    expect(citationUrl(citation, 'http://127.0.0.1:5173')).toBe(
      'http://127.0.0.1:5173/corpus/doc-1?page_from=0&page_to=2',
    )
  })
})
