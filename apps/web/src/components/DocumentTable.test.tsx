// @vitest-environment jsdom
import userEvent from '@testing-library/user-event'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { TableRow } from '@/lib/document'

import { DocumentTable } from './DocumentTable'

const TEST_ROWS: TableRow[] = [
  {
    header: true,
    cells: [
      { text: 'Товар', colspan: 1, rowspan: 1, header: true },
      { text: 'Количество', colspan: 1, rowspan: 1, header: true },
      { text: 'Цена', colspan: 1, rowspan: 1, header: true },
    ],
  },
  {
    header: false,
    cells: [
      { text: 'Бумага', colspan: 1, rowspan: 1, header: false },
      { text: '10', colspan: 1, rowspan: 1, header: false },
      { text: '100,00', colspan: 1, rowspan: 1, header: false },
    ],
  },
  {
    header: false,
    cells: [
      { text: 'Карандаш', colspan: 1, rowspan: 1, header: false },
      { text: '2', colspan: 1, rowspan: 1, header: false },
      { text: '50,50', colspan: 1, rowspan: 1, header: false },
    ],
  },
]

describe('DocumentTable', () => {
  it('renders headers and cells', () => {
    render(<DocumentTable rows={TEST_ROWS} query="" />)
    expect(screen.getByText('Товар')).toBeInTheDocument()
    expect(screen.getByText('Бумага')).toBeInTheDocument()
    expect(screen.getByText('Карандаш')).toBeInTheDocument()
  })

  it('sorts numeric columns on header click', async () => {
    const user = userEvent.setup()
    render(<DocumentTable rows={TEST_ROWS} query="" />)

    const priceHeader = screen.getByRole('button', { name: /Цена/ })
    // Click 1 -> asc: 50,50 before 100,00
    await user.click(priceHeader)
    let cells = screen.getAllByRole('cell')
    expect(cells[2]).toHaveTextContent('50,50')
    expect(cells[5]).toHaveTextContent('100,00')

    // Click 2 -> desc: 100,00 before 50,50
    await user.click(priceHeader)
    cells = screen.getAllByRole('cell')
    expect(cells[2]).toHaveTextContent('100,00')
    expect(cells[5]).toHaveTextContent('50,50')
  })

  it('filters rows by search term', async () => {
    const user = userEvent.setup()
    render(<DocumentTable rows={TEST_ROWS} query="" />)

    // Open actions menu and click "Поиск по таблице"
    await user.click(screen.getByRole('button', { name: 'Действия с таблицей' }))
    await user.click(screen.getByRole('menuitem', { name: 'Поиск по таблице' }))

    const searchInput = screen.getByPlaceholderText('Поиск по строкам таблицы...')
    await user.type(searchInput, 'Бумага')

    expect(screen.getByText('Бумага')).toBeInTheDocument()
    expect(screen.queryByText('Карандаш')).not.toBeInTheDocument()
  })

  it('shows totals row with sum and average calculation', async () => {
    const user = userEvent.setup()
    render(<DocumentTable rows={TEST_ROWS} query="" />)

    await user.click(screen.getByRole('button', { name: 'Действия с таблицей' }))
    await user.click(screen.getByRole('menuitem', { name: 'Показать строку итогов' }))

    expect(screen.getByText('Итого:')).toBeInTheDocument()
    // Sum of 10 + 2 = 12
    expect(screen.getByText('12')).toBeInTheDocument()
    // Sum of 100.00 + 50.50 = 150,50
    expect(screen.getByText('150,50')).toBeInTheDocument()
  })

  it('opens and closes fullscreen mode', async () => {
    const user = userEvent.setup()
    render(<DocumentTable rows={TEST_ROWS} query="" />)

    await user.click(screen.getByRole('button', { name: 'Действия с таблицей' }))
    await user.click(screen.getByRole('menuitem', { name: 'На весь экран' }))

    expect(screen.getByRole('dialog', { name: 'Таблица на весь экран' })).toBeInTheDocument()

    // Close on CloseButton
    await user.click(screen.getByRole('button', { name: 'Закрыть полноэкранный режим' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
