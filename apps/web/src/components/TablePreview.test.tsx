// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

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

/** jsdom lays nothing out: the box's two widths are stubbed, as `useMoreBelow` tests do. */
function stubWidths(scrollWidth: number, clientWidth: number) {
  vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(scrollWidth)
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(clientWidth)
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('TablePreview', () => {
  it('draws the header as column headers', () => {
    render(<TablePreview rows={ROWS} />)
    expect(screen.getAllByRole('columnheader')).toHaveLength(2)
  })

  it('right-aligns numbers', () => {
    render(<TablePreview rows={ROWS} />)
    expect(screen.getByText('1').closest('[role="cell"]')?.className).toContain('text-right')
  })

  it('marks a total row', () => {
    // The row is the last of six body rows, so the cut has to be told to keep it: this test
    // is about the mark a total row carries, not about where the preview stops.
    render(<TablePreview rows={ROWS} max={6} />)
    expect(screen.getByText('Итого').closest('[role="cell"]')?.className).toContain('border-t-2')
  })

  it('shows five body rows by default, not six', () => {
    // ADR-0118 cuts the preview at five body rows: at six the fragment stops being a
    // fragment and starts being the table. The sixth row is named, not drawn.
    render(<TablePreview rows={ROWS} />)
    expect(screen.getByText('Сметана')).toBeInTheDocument()
    expect(screen.queryByText('Итого')).toBeNull()
    expect(screen.getByText('ещё 1 строка')).toBeInTheDocument()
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

  it('draws the grid while it fits, and says so', () => {
    stubWidths(554, 554)
    const { container } = render(<TablePreview rows={ROWS} />)
    expect(screen.getByRole('table')).toBeInTheDocument()
    expect(container.querySelector('dl')).toBeNull()
    expect(container.querySelector('[data-mode]')?.getAttribute('data-mode')).toBe('grid')
  })

  it('turns the same four columns into records when the box is too narrow', async () => {
    // ADR-0118: one card per row, the heading as the name — never one card per cell.
    stubWidths(322, 304)
    const { container } = render(<TablePreview rows={ROWS} />)
    await vi.waitFor(() => {
      expect(container.querySelector('[data-mode]')?.getAttribute('data-mode')).toBe('pairs')
    })
    expect(screen.queryByRole('table')).toBeNull()
    const list = container.querySelector('dl')
    // Five records for the five body rows the cut kept — not ten for ten cells.
    expect(list?.children).toHaveLength(5)
    // The heading names every record's first value: five rows, five names.
    expect(screen.getAllByText('Продукт')).toHaveLength(5)
  })

  it('survives a table that arrives empty and then has rows', () => {
    // The measurement hook must be called on every render: an early return before it made
    // the hook order depend on whether the data had landed yet (eslint, rules-of-hooks).
    stubWidths(554, 554)
    const { container, rerender } = render(<TablePreview rows={[]} />)
    expect(container.querySelector('[data-mode]')).toBeNull()
    rerender(<TablePreview rows={ROWS} />)
    expect(screen.getByRole('table')).toBeInTheDocument()
  })
})
