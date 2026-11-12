// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import type { TableRow } from '@/lib/document'

import { DocumentTable } from './DocumentTable'

const ROWS: TableRow[] = [
  {
    header: true,
    cells: [
      { text: 'Наименование', colspan: 1, rowspan: 1, header: true },
      { text: 'Сумма', colspan: 1, rowspan: 1, header: true },
    ],
  },
  {
    header: false,
    cells: [
      { text: 'Аренда', colspan: 1, rowspan: 1, header: false },
      { text: '120 000', colspan: 1, rowspan: 1, header: false },
    ],
  },
]

describe('DocumentTable', () => {
  it('offers every format the module can produce, Markdown included', async () => {
    // `toMarkdown` was written and tested with the two exporters beside it and then never
    // reached a reader: an unpromised format is a dead one (ADR-0098).
    render(<DocumentTable rows={ROWS} query="" />)

    await userEvent.click(screen.getByRole('button', { name: 'Действия с таблицей' }))

    expect(screen.getByRole('menuitem', { name: 'Копировать как текст' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Копировать как Markdown' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Скачать CSV' })).toBeInTheDocument()
  })

  it('draws the declared header as a header row and numbers as numbers', () => {
    render(<DocumentTable rows={ROWS} query="" />)

    expect(screen.getByRole('columnheader', { name: 'Сумма' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: '120 000' })).toHaveClass('text-right')
  })
})
