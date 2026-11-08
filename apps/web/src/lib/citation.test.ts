import { describe, expect, it } from 'vitest'

import type { Citation } from '@/api/types'

import { citationPath, citationUrl, citedBlocks } from './citation'

const citation: Citation = {
  block_ids: [],
  chunk_id: 'chunk-1',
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

describe('the blocks a citation names', () => {
  it('travels in the address so the page marks the passage, not the whole page', () => {
    expect(citationPath({ ...citation, block_ids: ['b1', 'b2'] })).toBe(
      '/corpus/doc-1?page_from=0&page_to=2&blocks=b1%2Cb2',
    )
  })

  it('leaves the address alone when the record has no blocks', () => {
    // Every citation written before `block_ids` existed has none: the link must stay
    // exactly the link it was, not gain an empty parameter.
    expect(citationPath(citation)).not.toContain('blocks')
    expect(citedBlocks(citation)).toEqual([])
  })

  it('ignores an empty id instead of marking nothing by name', () => {
    expect(citedBlocks({ ...citation, block_ids: ['b1', '', 'b2'] })).toEqual(['b1', 'b2'])
  })
})

describe('citationUrl', () => {
  it('becomes an address a person can paste into an email', () => {
    expect(citationUrl(citation, 'http://127.0.0.1:5173')).toBe(
      'http://127.0.0.1:5173/corpus/doc-1?page_from=0&page_to=2',
    )
  })
})
