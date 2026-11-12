// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { SearchHit } from '@/api/types'

import { SearchHitRow } from './SearchHitRow'

const to = vi.hoisted(() => ({ search: undefined as Record<string, unknown> | undefined }))

vi.mock('@tanstack/react-router', () => ({
  Link: ({
    children,
    search,
    ...rest
  }: {
    children: React.ReactNode
    search?: Record<string, unknown>
  }) => {
    to.search = search
    return <a {...rest}>{children}</a>
  },
}))

function hit(overrides: Partial<SearchHit> = {}): SearchHit {
  return {
    chunk_id: 'c1',
    document_id: 'doc1',
    page_from: 2,
    page_to: 2,
    score: 1,
    score_kind: 'cosine',
    source: '',
    text: 'Оплата вносится до 5-го числа',
    text_plain: 'Оплата вносится до 5-го числа',
    snippet: 'Оплата вносится до 5-го числа',
    snippet_plain: 'Оплата вносится до 5-го числа',
    block_ids: ['b7'],
    matched: true,
    table: false,
    ...overrides,
  }
}

const DOC = { name: 'Договор', pages: 6, file: 'dogovor.pdf' }

describe('SearchHitRow', () => {
  it('opens the page on the passage the row quotes', () => {
    render(<SearchHitRow hit={hit()} document={DOC} file={undefined} query="оплата" />)

    // The row is a list item; the link inside it carries the address.
    expect(screen.getByTitle('Договор')).toBeInTheDocument()
    // The address is the one a citation opens: the page marks the blocks (ADR-0096).
    expect(to.search).toMatchObject({ page_from: 2, page_to: 2, blocks: ['b7'] })
  })

  it('marks the words the server matched', () => {
    render(<SearchHitRow hit={hit()} document={DOC} file={undefined} query="оплата" />)

    expect(screen.getAllByText('Оплата')[0]?.tagName).toBe('MARK')
  })

  it('marks nothing in a row the server filed as a near-miss', () => {
    // A row under «ближайшее по смыслу» shares no word with the query; lighting a
    // coincidental stem there would undo the boundary the list just drew.
    render(
      <SearchHitRow
        hit={hit({ matched: false, snippet: 'Оплата', snippet_plain: 'Оплата' })}
        document={DOC}
        file={undefined}
        query="оплата"
      />,
    )

    expect(screen.queryAllByText('Оплата').every((node) => node.tagName !== 'MARK')).toBe(true)
  })

  it('prints a page number only when there is a page to choose', () => {
    const { rerender } = render(
      <SearchHitRow hit={hit()} document={DOC} file={undefined} query="оплата" />,
    )
    expect(screen.getByText('стр. 3')).toBeInTheDocument()

    rerender(
      <SearchHitRow
        hit={hit({ page_from: 0, page_to: 0 })}
        document={{ ...DOC, pages: 1 }}
        file={undefined}
        query="оплата"
      />,
    )
    expect(screen.queryByText(/стр\./)).not.toBeInTheDocument()
  })
})

describe('SearchHitRow, on a table', () => {
  it('says the window is a row of a table and not a sentence', () => {
    render(
      <SearchHitRow
        hit={hit({ table: true, snippet_plain: '| Наименование\u00a0·\u00a0Арендная плата' })}
        document={DOC}
        file={undefined}
        query="арендная"
      />,
    )

    expect(screen.getByText('Строка таблицы')).toBeInTheDocument()
  })

  it('says nothing of the kind about prose', () => {
    render(<SearchHitRow hit={hit()} document={DOC} file={undefined} query="оплата" />)

    expect(screen.queryByText('Строка таблицы')).not.toBeInTheDocument()
  })
})
