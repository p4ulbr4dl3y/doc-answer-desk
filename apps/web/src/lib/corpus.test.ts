import { describe, expect, it } from 'vitest'

import type { DocumentInfo } from '@/api/types'
import {
  encodeTag,
  filterDocuments,
  hasTag,
  isFiltering,
  matchesFilters,
  originFacets,
  originLabel,
  parseTag,
  readerTags,
  tagFacets,
  tagLabel,
  toggleOrigin,
  toggleTag,
} from './corpus'

function doc(id: string, origin: string, attrs: Record<string, string> = {}): DocumentInfo {
  return {
    document_id: id,
    title: id,
    chunks: 1,
    page_from: 0,
    page_to: 0,
    source: '',
    source_name: '',
    content_hash: '',
    title_source: 'ocr',
    heading: '',
    origin,
    attrs,
  } as DocumentInfo
}

const DOCUMENTS = [
  doc('a', 'upload', { collection: '2026', kind: 'договор' }),
  doc('b', 'upload', { collection: '2026' }),
  doc('c', 'connector', { collection: '2025' }),
]

describe('origin facets', () => {
  it('counts only the origins that exist, in a stable order', () => {
    expect(originFacets(DOCUMENTS)).toEqual([
      { origin: 'upload', count: 2 },
      { origin: 'connector', count: 1 },
    ])
  })

  it('keeps a row with no recorded origin in its own bucket', () => {
    const mixed = [...DOCUMENTS, doc('d', ''), doc('e', '')]
    expect(originFacets(mixed)).toEqual([
      { origin: 'upload', count: 2 },
      { origin: 'connector', count: 1 },
      { origin: 'unknown', count: 2 },
    ])
    // The bucket is reachable by a filter, and the empty token never is.
    expect(filterDocuments(mixed, { origins: ['unknown'], tags: [] }).map((d) => d.document_id)) //
      .toEqual(['d', 'e'])
    expect(filterDocuments(mixed, { origins: ['upload'], tags: [] }).map((d) => d.document_id)) //
      .toEqual(['a', 'b'])
  })

  it('names an unknown origin without leaking its token', () => {
    expect(originLabel('upload')).toBe('Загруженные')
    expect(originLabel('something-new')).toBe('Без источника')
    expect(originLabel('')).toBe('Без источника')
  })
})

describe('tag facets', () => {
  it('collects key and value pairs, most used first', () => {
    expect(tagFacets(DOCUMENTS)).toEqual([
      { key: 'collection', value: '2026', count: 2 },
      { key: 'collection', value: '2025', count: 1 },
      { key: 'kind', value: 'договор', count: 1 },
    ])
  })

  it('renders a value-less tag as its name, and an unknown key as it arrived', () => {
    expect(tagLabel({ key: 'archive', value: '' })).toBe('archive')
    expect(tagLabel({ key: 'collection', value: '2026' })).toBe('Коллекция: 2026')
    expect(tagLabel({ key: 'year', value: '2025' })).toBe('Год: 2025')
    expect(tagLabel({ key: 'archive', value: '2026' })).toBe('archive: 2026')
  })
})

describe('reader tags', () => {
  it('keeps reader tags and drops OCR provenance', () => {
    expect(readerTags({ collection: '2026', dpi: '200', mode: 'base', ocr: 'unlimited' })).toEqual([
      { key: 'collection', value: '2026' },
    ])
  })

  it('builds no facet from provenance', () => {
    expect(tagFacets([doc('a', 'upload', { dpi: '200', ocr: 'unlimited' })])).toEqual([])
  })

  it('ignores a link that filters by a hidden key', () => {
    expect(parseTag('dpi=200')).toBeNull()
    expect(parseTag('collection=2026')).toEqual({ key: 'collection', value: '2026' })
  })
})

describe('tag links', () => {
  it('round-trips a tag through the URL, even with a comma and a equals sign', () => {
    const tag = { key: 'a=b', value: 'x, y' }
    const encoded = encodeTag(tag)
    expect(encoded).not.toContain(',')
    expect(parseTag(encoded)).toEqual(tag)
  })

  it('drops a fragment that is not a tag instead of inventing one', () => {
    expect(parseTag('collection')).toBeNull()
    expect(parseTag('=2026')).toBeNull()
    expect(parseTag('%E0%A4%A=1')).toBeNull()
  })
})

describe('filters', () => {
  it('requires every selected tag: two chips mean "both"', () => {
    const filters = {
      origins: [],
      tags: [
        { key: 'collection', value: '2026' },
        { key: 'kind', value: 'договор' },
      ],
    }
    expect(filterDocuments(DOCUMENTS, filters).map((item) => item.document_id)).toEqual(['a'])
  })

  it('applies origins and tags together', () => {
    const filters = { origins: ['upload' as const], tags: [{ key: 'collection', value: '2026' }] }
    expect(DOCUMENTS.filter((item) => matchesFilters(item, filters))).toHaveLength(2)
    expect(
      filterDocuments(DOCUMENTS, { origins: ['connector' as const], tags: [] }).map(
        (item) => item.document_id,
      ),
    ).toEqual(['c'])
  })

  it('keeps a document that lost its attrs when no tag is selected', () => {
    const bare = doc('d', 'upload')
    expect(matchesFilters(bare, { origins: [], tags: [] })).toBe(true)
  })

  it('toggles membership instead of appending duplicates', () => {
    const tag = { key: 'collection', value: '2026' }
    const one = toggleTag([], tag)
    expect(hasTag(one, tag)).toBe(true)
    expect(toggleTag(one, tag)).toEqual([])
    expect(toggleOrigin(['upload'], 'upload')).toEqual([])
    expect(toggleOrigin(['upload'], 'path')).toEqual(['upload', 'path'])
  })

  it('knows when nothing narrows the list', () => {
    expect(isFiltering({ origins: [], tags: [] })).toBe(false)
    expect(isFiltering({ origins: ['path'], tags: [] })).toBe(true)
    expect(isFiltering({ origins: [], tags: [{ key: 'a', value: '' }] })).toBe(true)
  })
})
