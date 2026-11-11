import { describe, expect, it } from 'vitest'

import type { DocumentInfo, DocumentsResponse } from '@/api/types'
import {
  encodeTag,
  filterParams,
  hasTag,
  headingOffer,
  isFiltering,
  originFacets,
  originLabel,
  parseTag,
  readerTags,
  tagFacets,
  tagLabel,
  tagParam,
  toggleOrigin,
  toggleTag,
} from './corpus'

/** A page as the server sends it: rows, a total, and the counts over the set behind them. */
function page(
  documents: DocumentInfo[],
  facets: {
    origins?: { origin: string; count: number }[]
    attrs?: { key: string; value: string; count: number }[]
  } = {},
): DocumentsResponse {
  return {
    namespace: 'n',
    documents,
    total: documents.length,
    next_after: null,
    facets: { origins: facets.origins ?? [], attrs: facets.attrs ?? [] },
  }
}

describe('origin facets', () => {
  it('prints the server counts in the order they arrived', () => {
    const listed = page([], {
      origins: [
        { origin: 'upload', count: 2 },
        { origin: 'connector', count: 1 },
      ],
    })
    expect(originFacets(listed)).toEqual([
      { origin: 'upload', count: 2 },
      { origin: 'connector', count: 1 },
    ])
  })

  it('keeps an unrecorded origin in the bucket the server counted', () => {
    const listed = page([], {
      origins: [
        { origin: 'upload', count: 2 },
        { origin: 'unknown', count: 3 },
      ],
    })
    expect(originFacets(listed)).toEqual([
      { origin: 'upload', count: 2 },
      { origin: 'unknown', count: 3 },
    ])
  })

  it('draws nothing before the first page arrives', () => {
    expect(originFacets(undefined)).toEqual([])
    expect(tagFacets(undefined)).toEqual([])
  })

  it('names an unknown origin without leaking its token', () => {
    expect(originLabel('upload')).toBe('Загруженные')
    expect(originLabel('something-new')).toBe('Без источника')
    expect(originLabel('')).toBe('Без источника')
  })
})

describe('tag facets', () => {
  it('takes key, value and count from the wire, most used first', () => {
    const listed = page([], {
      attrs: [
        { key: 'collection', value: '2026', count: 2 },
        { key: 'kind', value: 'договор', count: 1 },
      ],
    })
    expect(tagFacets(listed)).toEqual([
      { key: 'collection', value: '2026', count: 2 },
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
  it('shows what the row carries: the server already dropped provenance', () => {
    expect(readerTags({ collection: '2026' })).toEqual([{ key: 'collection', value: '2026' }])
    expect(readerTags(undefined)).toEqual([])
  })

  it('ignores a link that filters by a key the server refuses', () => {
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

describe('filter parameters', () => {
  it('sends a tag as key=value, unescaped: the HTTP client encodes the pair', () => {
    expect(tagParam({ key: 'a=b', value: 'x, y' })).toBe('a=b=x, y')
  })

  it('turns an empty chip set into an absent parameter, not an empty filter', () => {
    expect(filterParams({ origins: [], tags: [] })).toEqual({
      origins: undefined,
      attrs: undefined,
    })
    expect(
      filterParams({
        origins: ['upload', 'path'],
        tags: [{ key: 'collection', value: '2026' }],
      }),
    ).toEqual({ origins: ['upload', 'path'], attrs: ['collection=2026'] })
  })
})

describe('chips', () => {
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

describe('headingOffer', () => {
  it('offers the heading of a document nobody named', () => {
    expect(
      headingOffer({ display_name: 'scan.pdf', title: 'Акт', title_source: 'ocr', heading: 'Акт' }),
    ).toBe('Акт')
  })

  it('reads the OCR title where an older row has no heading of its own', () => {
    expect(headingOffer({ display_name: 'scan.pdf', title: 'Акт', title_source: '' })).toBe('Акт')
  })

  it('ends with a typed name, even one equal to the heading', () => {
    expect(
      headingOffer({ display_name: 'Акт', title: 'Акт', title_source: 'uploader', heading: 'Акт' }),
    ).toBe('')
  })

  it('has nothing to add where the heading is already the name on screen', () => {
    expect(headingOffer({ display_name: 'Акт', title: 'Акт', title_source: 'ocr' })).toBe('')
    expect(headingOffer({ display_name: 'scan.pdf', title: '', title_source: '' })).toBe('')
  })
})
