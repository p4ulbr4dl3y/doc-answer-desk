import { describe, expect, it } from 'vitest'

import {
  CORPUS_PAGE_SIZE,
  MAX_PAGE_SIZE,
  chatSearch,
  corpusSearch,
  cursorValue,
  documentSearch,
  intValue,
  limitValue,
  matchKindLabel,
  queueSearch,
  searchSearch,
  splitHits,
  stringifySearch,
} from './search'

import type { SearchHit } from '@/api/types'

function hit(overrides: Partial<SearchHit> = {}): SearchHit {
  const text = overrides.text ?? 'Срок действия договора'
  return {
    chunk_id: 'c1',
    document_id: 'doc-1',
    page_from: 1,
    page_to: 1,
    score: -1,
    score_kind: 'rerank',
    source: 'llamacpp:reranker',
    text,
    // The server sends a window of the chunk; unless a test says otherwise, this chunk is
    // its own window.
    snippet: text,
    // The server also sends the same two texts without markup; a test that does not say
    // otherwise is looking at a fragment with no markup in it.
    text_plain: text,
    snippet_plain: text,
    ...overrides,
  }
}

describe('cursorValue', () => {
  it('trims a non-empty string', () => {
    expect(cursorValue('  doc-2 ')).toBe('doc-2')
  })

  it('rejects everything that is not a cursor', () => {
    expect(cursorValue(undefined)).toBeUndefined()
    expect(cursorValue('')).toBeUndefined()
    expect(cursorValue('   ')).toBeUndefined()
    expect(cursorValue(42)).toBeUndefined()
  })

  it('takes the first value of a repeated param', () => {
    expect(cursorValue(['a', 'b'])).toBe('a')
  })
})

describe('intValue', () => {
  it('parses digits and numeric strings', () => {
    expect(intValue('7')).toBe(7)
    expect(intValue(7)).toBe(7)
  })

  it('rejects garbage instead of returning NaN', () => {
    expect(intValue('7.5')).toBeUndefined()
    expect(intValue('-1')).toBeUndefined()
    expect(intValue('abc')).toBeUndefined()
    expect(intValue('')).toBeUndefined()
    expect(intValue(null)).toBeUndefined()
  })

  it('respects an explicit range', () => {
    expect(intValue('0', { min: 1, max: 10 })).toBeUndefined()
    expect(intValue('11', { min: 1, max: 10 })).toBeUndefined()
    expect(intValue('10', { min: 1, max: 10 })).toBe(10)
  })
})

describe('limitValue', () => {
  it('falls back to the page size for missing or out-of-range values', () => {
    expect(limitValue(undefined)).toBe(CORPUS_PAGE_SIZE)
    expect(limitValue('0')).toBe(CORPUS_PAGE_SIZE)
    expect(limitValue(String(MAX_PAGE_SIZE + 1))).toBe(CORPUS_PAGE_SIZE)
  })

  it('keeps a valid page size', () => {
    expect(limitValue('200')).toBe(200)
  })
})

describe('corpusSearch', () => {
  it('returns only the limit when nothing narrows the list', () => {
    expect(corpusSearch({})).toEqual({ limit: CORPUS_PAGE_SIZE })
  })

  it('keeps a limit the link asked for', () => {
    expect(corpusSearch({ limit: '25' })).toEqual({ limit: 25 })
  })

  it('keeps an order the screen can show', () => {
    expect(corpusSearch({ sort: 'pages' })).toEqual({ limit: CORPUS_PAGE_SIZE, sort: 'pages' })
    expect(corpusSearch({ sort: 'title' })).toEqual({ limit: CORPUS_PAGE_SIZE, sort: 'title' })
  })

  it('drops an order the screen has no control for', () => {
    // `chunks` is on the wire but not in the list: an invisible order looks like a bug.
    expect(corpusSearch({ sort: 'chunks' })).toEqual({ limit: CORPUS_PAGE_SIZE })
    expect(corpusSearch({ sort: '' })).toEqual({ limit: CORPUS_PAGE_SIZE })
  })

  it('drops a cursor it cannot render: the list pages itself', () => {
    expect(corpusSearch({ after: 'doc-9', limit: '25' })).toEqual({ limit: 25 })
  })
})

describe('documentSearch', () => {
  it('has no window when both bounds are absent', () => {
    expect(documentSearch({})).toEqual({})
  })

  it('reads a two-sided window', () => {
    expect(documentSearch({ page_from: '2', page_to: '5' })).toEqual({ page_from: 2, page_to: 5 })
  })

  it('collapses a single bound to one page', () => {
    expect(documentSearch({ page_from: '3' })).toEqual({ page_from: 3, page_to: 3 })
    expect(documentSearch({ page_to: '3' })).toEqual({ page_from: 3, page_to: 3 })
  })

  it('swaps reversed bounds', () => {
    expect(documentSearch({ page_from: '5', page_to: '2' })).toEqual({ page_from: 2, page_to: 5 })
  })

  it('ignores a broken bound instead of producing a partial window', () => {
    expect(documentSearch({ page_from: 'abc', page_to: '4' })).toEqual({
      page_from: 4,
      page_to: 4,
    })
  })

  it('drops a chunk id from an old citation link', () => {
    expect(documentSearch({ page_from: '1', chunk: 'c-1' })).toEqual({
      page_from: 1,
      page_to: 1,
    })
  })
})

describe('queueSearch', () => {
  it('keeps a job id', () => {
    expect(queueSearch({ job: 'abc123' })).toEqual({ job: 'abc123' })
  })

  it('is empty without one', () => {
    expect(queueSearch({})).toEqual({})
  })
})

describe('searchSearch', () => {
  it('reads a full request out of a link', () => {
    expect(
      searchSearch({ q: 'сроки оплаты', k: '20', candidates: '100', max_per_document: '2' }),
    ).toEqual({ q: 'сроки оплаты', k: 20, candidates: 100, max_per_document: 2 })
  })

  it('drops out-of-range bounds instead of trusting the URL', () => {
    expect(
      searchSearch({ q: 'оплата', k: '999', candidates: '0', max_per_document: '-1' }),
    ).toEqual({ q: 'оплата' })
  })

  it('accepts both a comma list and repeated params for documents', () => {
    expect(searchSearch({ docs: 'doc-1, doc-2' }).docs).toEqual(['doc-1', 'doc-2'])
    expect(searchSearch({ docs: ['doc-1', 'doc-2,doc-3'] }).docs).toEqual([
      'doc-1',
      'doc-2',
      'doc-3',
    ])
  })

  it('is empty when the URL carries nothing', () => {
    expect(searchSearch({})).toEqual({})
  })
})

describe('chatSearch', () => {
  it('carries the question, the documents and the window', () => {
    expect(
      chatSearch({
        q: 'акт',
        docs: 'doc-1,doc-2',
        k: '20',
        candidates: '100',
        max_per_document: '2',
      }),
    ).toEqual({
      q: 'акт',
      docs: ['doc-1', 'doc-2'],
      k: 20,
      candidates: 100,
      max_per_document: 2,
    })
  })

  it('reads an explicit opt-out from the strict filter', () => {
    expect(chatSearch({ docs: 'doc-1', strict: 'false' })).toEqual({
      docs: ['doc-1'],
      strict: false,
    })
    expect(chatSearch({ docs: 'doc-1', strict: '1' })).toEqual({ docs: ['doc-1'] })
  })
})

describe('matchKindLabel', () => {
  it('speaks about the match, not about the ranking formula', () => {
    expect(matchKindLabel('cosine')).toBe('по смыслу')
    expect(matchKindLabel('bm25')).toBe('по словам')
    expect(matchKindLabel('rrf')).toBe('смешанный')
    expect(matchKindLabel('unknown')).toBe('найденный')
  })
})

describe('stringifySearch', () => {
  it('writes a document list as a readable comma list', () => {
    expect(stringifySearch({ q: 'оплата', docs: ['doc-1', 'doc-2'] })).toBe(
      '?q=%D0%BE%D0%BF%D0%BB%D0%B0%D1%82%D0%B0&docs=doc-1%2Cdoc-2',
    )
  })

  it('drops empty values instead of writing them into the link', () => {
    expect(stringifySearch({ q: '', docs: [], k: undefined })).toBe('')
  })
})

describe('splitHits', () => {
  it('tells apart a fragment that holds the words from one that only looks close', () => {
    const { exact, related } = splitHits(
      [hit(), hit({ chunk_id: 'c2', document_id: 'doc-2', text: 'Порядок расчётов' })],
      'срок договора',
    )
    expect(exact.map((item) => item.chunk_id)).toEqual(['c1'])
    expect(related.map((item) => item.chunk_id)).toEqual(['c2'])
  })

  it('judges a fragment by the window it prints, not by the chunk behind it', () => {
    const { exact, related } = splitHits(
      [
        hit({
          text: 'Преамбула без отношения к делу. Сроки оплаты — тридцать дней.',
          // The server could not place the query and returned the chunk's head: the words
          // are in the chunk, but they are not on the screen.
          snippet: 'Преамбула без отношения к делу.',
          snippet_plain: 'Преамбула без отношения к делу.',
        }),
      ],
      'сроки оплаты',
    )
    expect(exact).toHaveLength(0)
    expect(related).toHaveLength(1)
  })

  it('reads the words out of the plain window the server sent', () => {
    const { exact } = splitHits(
      [
        hit({
          text: '<table><tr><th>Срок поставки</th></tr></table>',
          snippet: '<table><tr><th>Срок поставки</th></tr></table>',
          snippet_plain: 'Срок поставки',
        }),
      ],
      'срок',
    )
    expect(exact).toHaveLength(1)
  })

  it('collapses an overlapping window that repeats the same paragraph', () => {
    const { exact } = splitHits(
      [
        hit({ chunk_id: 'c1', page_to: 2 }),
        hit({ chunk_id: 'c2', page_from: 2, page_to: 3, score: -2 }),
      ],
      'срок',
    )
    expect(exact.map((item) => item.chunk_id)).toEqual(['c1'])
  })

  it('keeps the same paragraph from another document: it is another place', () => {
    const { exact } = splitHits(
      [
        hit({ chunk_id: 'c1', document_id: 'doc-1' }),
        hit({ chunk_id: 'c2', document_id: 'doc-2' }),
      ],
      'срок',
    )
    expect(exact).toHaveLength(2)
  })

  it('claims nothing about a query with no words in it', () => {
    const { exact, related } = splitHits([hit({ text: 'Порядок расчётов' })], 'я')
    expect(exact).toHaveLength(1)
    expect(related).toHaveLength(0)
  })

  it('puts everything in related when the words never appear', () => {
    const { exact, related } = splitHits([hit({ text: 'Порядок расчётов' })], 'zzzqqqxxx')
    expect(exact).toHaveLength(0)
    expect(related).toHaveLength(1)
  })
})
