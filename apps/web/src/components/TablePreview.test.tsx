// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { TablePreview } from './TablePreview'
import type { TableRow } from '@/lib/document'

function cell(text: string, header = false) {
  return { text, colspan: 1, rowspan: 1, header }
}

function row(cells: TableRow['cells'], header = false): TableRow {
  return { cells, header }
}

const ROWS: TableRow[] = [
  row([cell('№', true), cell('Продукт', true)], true),
  row([cell('1'), cell('Сыр')]),
  row([cell('2'), cell('Молоко')]),
  row([cell('3'), cell('Кефир')]),
  row([cell('4'), cell('Творог')]),
  row([cell('5'), cell('Сметана')]),
  row([cell('Итого'), cell('15')]),
]

describe('TablePreview', () => {
  it('draws the header as th elements', () => {
    const { container } = render(<TablePreview rows={ROWS} />)
    expect(container.querySelectorAll('thead th')).toHaveLength(2)
  })

  it('right-aligns numbers', () => {
    render(<TablePreview rows={ROWS} />)
    expect(screen.getByText('1').closest('td')?.className).toContain('text-right')
  })

  it('marks a total row', () => {
    render(<TablePreview rows={ROWS} />)
    expect(screen.getByText('Итого').closest('td')?.className).toContain('border-t-2')
  })

  it('cuts the body at max and names the rest', () => {
    render(<TablePreview rows={ROWS} max={2} />)
    expect(screen.getByText('Сыр')).toBeInTheDocument()
    expect(screen.getByText('Молоко')).toBeInTheDocument()
    expect(screen.queryByText('Кефир')).toBeNull()
    expect(screen.getByText('ещё 4 строки')).toBeInTheDocument()
  })

  it('highlights the query inside a cell', () => {
    const { container } = render(<TablePreview rows={ROWS} query="Сыр" />)
    expect(container.querySelector('mark[data-hit="true"]')).not.toBeNull()
  })
})
