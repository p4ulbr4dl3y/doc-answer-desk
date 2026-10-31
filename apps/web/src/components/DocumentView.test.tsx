// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { Block } from '@/lib/document'

import { DocumentView } from './DocumentView'

const BLOCKS: Block[] = [
  { kind: 'heading', text: 'Раздел 1. Оплата' },
  { kind: 'paragraph', text: 'Оплата в течение 30 календарных дней' },
  {
    kind: 'table',
    rows: [
      { header: true, cells: [{ text: 'Срок', colspan: 1, rowspan: 1, header: true }] },
      { header: false, cells: [{ text: '30', colspan: 1, rowspan: 1, header: false }] },
    ],
  },
]

describe('DocumentView', () => {
  it('renders headings, paragraphs and tables as real elements', () => {
    render(<DocumentView blocks={BLOCKS} query="" />)

    expect(screen.getByRole('heading', { name: 'Раздел 1. Оплата' })).toBeInTheDocument()
    expect(screen.getByText('Оплата в течение 30 календарных дней')).toBeInTheDocument()
    expect(screen.getByRole('table')).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Срок' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: '30' })).toBeInTheDocument()
  })

  it('highlights the query without dropping the surrounding text', () => {
    render(<DocumentView blocks={BLOCKS} query="30" />)

    const marks = screen.getAllByText('30', { selector: 'mark' })
    expect(marks.length).toBeGreaterThan(0)
    expect(screen.getByText(/календарных дней/)).toBeInTheDocument()
  })
})
