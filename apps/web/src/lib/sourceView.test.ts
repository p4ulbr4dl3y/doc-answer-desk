import { describe, expect, it } from 'vitest'

import type { Citation } from '@/api/types'

import {
  citationSearch,
  rowNumbers,
  sourceGroups,
  sourceMissing,
  sourceName,
  sourceUnnamed,
} from './sourceView'

const base: Citation = {
  document_id: 'doc-1',
  chunk_id: 'chunk-1',
  claim: '',
  document_title: 'Договор',
  file_label: 'dogovor.pdf',
  page_count: 4,
  page_from: 1,
  page_to: 1,
  snippet: 'фрагмент',
  snippet_plain: 'фрагмент',
  source: 'upload:dogovor.pdf',
  block_ids: ['b1'],
  evidence_empty: false,
  evidence_spans: [],
  evidence_terms: [],
  evidence_trivial: false,
  highlight_terms: [],
}

describe('sourceGroups', () => {
  it('prints one row for two passages of one page and keeps both numbers', () => {
    const groups = sourceGroups([base, { ...base, chunk_id: 'chunk-2', block_ids: ['b2'] }])

    expect(groups).toHaveLength(1)
    expect(groups[0]?.numbers).toEqual([1, 2])
    expect(rowNumbers(groups[0]?.numbers ?? [])).toBe('1, 2')
  })

  it('keeps two pages of one document apart', () => {
    const groups = sourceGroups([base, { ...base, chunk_id: 'chunk-3', page_from: 2, page_to: 2 }])

    expect(groups.map((group) => group.key)).toEqual(['doc-1:1:1', 'doc-1:2:2'])
  })

  it('does not merge two documents that share a page number', () => {
    const groups = sourceGroups([base, { ...base, document_id: 'doc-2' }])

    expect(groups).toHaveLength(2)
  })

  it('opens the row on the first citation of the place', () => {
    const second = { ...base, chunk_id: 'chunk-2' }
    expect(sourceGroups([base, second])[0]?.citation.chunk_id).toBe('chunk-1')
  })
})

describe('a source as a row', () => {
  const documents = new Map([['doc-1', { title: 'Аренда', missing: false, pages: 4 }]])

  it('names the document by the one rule', () => {
    expect(sourceName(documents, 'doc-1')).toBe('Аренда')
  })

  it('says a document is gone instead of naming it "Документ"', () => {
    const gone = new Map([['doc-1', { title: null, missing: true }]])
    expect(sourceName(gone, 'doc-1')).toBe('Документ больше недоступен')
    expect(sourceMissing(base, gone)).toBe(true)
  })
})

describe('citationSearch', () => {
  it('opens the page the citation names', () => {
    expect(citationSearch(base)).toEqual({ page_from: 1, page_to: 1, blocks: ['b1'] })
  })

  it('drops a block id that cannot name a block on the page', () => {
    expect(citationSearch({ ...base, block_ids: ['b1', '<script>'] })).toEqual({
      page_from: 1,
      page_to: 1,
      blocks: ['b1'],
    })
  })

  it('carries no empty block list', () => {
    expect(citationSearch({ ...base, block_ids: [] })).not.toHaveProperty('blocks')
  })
})

describe('a fragment of a live turn', () => {
  it('is unnamed, not gone: the answer has not named anything yet', () => {
    const live = new Map([['doc-9', { title: null, missing: false, unnamed: true }]])
    expect(sourceName(live, 'doc-9')).toBe('Документ')
    expect(sourceMissing({ ...base, document_id: 'doc-9' }, live)).toBe(false)
    expect(sourceUnnamed(live, 'doc-9')).toBe(true)
  })

  it('stops being unnamed as soon as the answer names it', () => {
    const named = new Map([['doc-9', { title: 'Акт', missing: false }]])
    expect(sourceName(named, 'doc-9')).toBe('Акт')
    expect(sourceUnnamed(named, 'doc-9')).toBe(false)
  })
})
