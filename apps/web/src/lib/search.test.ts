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
  parseSearch,
  queueSearch,
  searchSearch,
  stringifySearch,
} from './search'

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
    expect(corpusSearch({ sort: 'added' })).toEqual({ limit: CORPUS_PAGE_SIZE, sort: 'added' })
    expect(corpusSearch({ sort: 'title' })).toEqual({ limit: CORPUS_PAGE_SIZE, sort: 'title' })
  })

  it('drops an order the screen has no control for', () => {
    // `chunks` is on the wire but not in the list: an invisible order looks like a bug.
    expect(corpusSearch({ sort: 'chunks' })).toEqual({ limit: CORPUS_PAGE_SIZE })
    expect(corpusSearch({ sort: '' })).toEqual({ limit: CORPUS_PAGE_SIZE })
  })

  it('opens the default order for a link saved before the page order was retired', () => {
    // «По числу страниц» left the control (ADR-0095); the link must still open the list.
    expect(corpusSearch({ sort: 'pages' })).toEqual({ limit: CORPUS_PAGE_SIZE })
  })

  it('takes a retired order out of the address, not only out of its own answer', () => {
    // The router lays the validated search over the raw one, so a key that is merely
    // absent keeps its raw value - and `sort=pages` went on to the server.
    const raw = { sort: 'pages' }
    expect({ ...raw, ...corpusSearch(raw) }.sort).toBeUndefined()
    // A plain address stays plain: nothing to remove, nothing added.
    expect('sort' in corpusSearch({})).toBe(false)
  })

  it('drops a cursor it cannot render: the list pages itself', () => {
    expect(corpusSearch({ after: 'doc-9', limit: '25' })).toEqual({ limit: 25 })
  })

  it('keeps a non-empty search query and drops blank ones', () => {
    expect(corpusSearch({ q: '  договор ' })).toEqual({ limit: CORPUS_PAGE_SIZE, q: 'договор' })
    expect(corpusSearch({ q: '   ' })).toEqual({ limit: CORPUS_PAGE_SIZE })
  })

  it('drops retired origins links without leaving them in the URL', () => {
    const raw = { origins: 'upload' }
    expect({ ...raw, ...corpusSearch(raw) }.origins).toBeUndefined()
    expect('origins' in corpusSearch({})).toBe(false)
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

  it('keeps scan and split view modes while omitting default text and invalid values', () => {
    expect(documentSearch({ view: 'scan' })).toEqual({ view: 'scan' })
    expect(documentSearch({ page_from: '0', page_to: '2', view: 'split' })).toEqual({
      page_from: 0,
      page_to: 2,
      view: 'split',
    })
    expect(documentSearch({ view: 'text' })).toEqual({})
    expect(documentSearch({ view: 'unknown' })).toEqual({})
    expect(documentSearch({ view: ['scan', 'split'] })).toEqual({ view: 'scan' })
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

describe('parseSearch', () => {
  it('keeps a question that looks like JSON as the text the user typed', () => {
    for (const text of ['5', 'true', 'null', '[1]', '{"a":1}']) {
      const search = parseSearch(stringifySearch({ q: text }))
      expect(chatSearch(search).q).toBe(text)
    }
  })

  it('round-trips the chat knobs through the link', () => {
    const link = stringifySearch({ q: 'оплата', docs: ['doc-1', 'doc-2'], k: 12 })
    expect(chatSearch(parseSearch(link))).toEqual({ q: 'оплата', docs: ['doc-1', 'doc-2'], k: 12 })
  })

  it('reads a repeated key as a list', () => {
    expect(chatSearch(parseSearch('?docs=a&docs=b')).docs).toEqual(['a', 'b'])
  })
})
