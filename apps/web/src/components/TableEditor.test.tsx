// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'

import type { TableRow } from '@/lib/page-table'

import { TableEditor } from './TableEditor'

function row(texts: readonly string[], header = false): TableRow {
  return {
    header,
    cells: texts.map((text) => ({ text, colspan: 1, rowspan: 1, header })),
  }
}

const ROWS: TableRow[] = [row(['Наименование', 'Сумма'], true), row(['Аренда', '120 000'])]

/** The editor is controlled: what the reader types lives in the draft above it. */
function Harness({ initial = ROWS }: { initial?: TableRow[] }) {
  const [rows, setRows] = useState(initial)
  return <TableEditor rows={rows} label="Таблица блока 1" onChange={setRows} />
}

describe('TableEditor', () => {
  it('opens every cell as a field named by its row and its column', () => {
    render(<Harness />)

    expect(
      screen.getByRole('textbox', { name: 'Таблица блока 1: строка 1, столбец 1' }),
    ).toHaveValue('Наименование')
    expect(
      screen.getByRole('textbox', { name: 'Таблица блока 1: строка 2, столбец 2' }),
    ).toHaveValue('120 000')
  })

  it('lets the reader rewrite the one value they came for', async () => {
    const user = userEvent.setup()
    render(<Harness />)

    const field = screen.getByRole('textbox', { name: 'Таблица блока 1: строка 2, столбец 2' })
    await user.clear(field)
    await user.type(field, '150 000')

    expect(field).toHaveValue('150 000')
  })

  it('adds and drops a row, and does not leave the table without one', async () => {
    const user = userEvent.setup()
    render(<Harness />)

    await user.click(screen.getByRole('button', { name: 'Добавить строку' }))
    expect(screen.getAllByRole('row')).toHaveLength(3)
    // The new row stands under the one the reader pointed at, empty and ready.
    expect(
      screen.getByRole('textbox', { name: 'Таблица блока 1: строка 3, столбец 1' }),
    ).toHaveValue('')

    await user.click(screen.getByRole('button', { name: 'Удалить строку 2' }))
    expect(screen.getAllByRole('row')).toHaveLength(2)
    expect(
      screen.queryByRole('textbox', { name: 'Таблица блока 1: строка 2, столбец 1' }),
    ).toHaveValue('')
  })

  it('says a merge rather than hiding it', () => {
    // A merged cell is the document's own layout: the grid keeps it and tells the reader what
    // it covers, because a span that vanished here would vanish from the file too.
    render(
      <Harness
        initial={[
          {
            header: false,
            cells: [
              { text: 'Раздел 1', colspan: 1, rowspan: 2, header: false },
              { text: 'Сумма', colspan: 1, rowspan: 1, header: false },
            ],
          },
          row(['100']),
        ]}
      />,
    )

    expect(screen.getByText(/объединено: 2 строки/)).toBeInTheDocument()
  })

  it('marks the first row as the table’s header, and takes it back', async () => {
    const user = userEvent.setup()
    render(<Harness />)

    // The first row is the header because its cells are header cells: one switch, one fact.
    const toggle = screen.getByRole('button', { name: 'Шапка есть' })
    expect(toggle).toHaveAttribute('aria-pressed', 'true')

    await user.click(toggle)
    expect(screen.getByRole('button', { name: 'Шапки нет' })).toHaveAttribute(
      'aria-pressed',
      'false',
    )
  })

  it('moves down the column on Enter, the way a table is filled in', async () => {
    const user = userEvent.setup()
    render(<Harness />)

    await user.click(screen.getByRole('textbox', { name: 'Таблица блока 1: строка 1, столбец 1' }))
    await user.keyboard('{Enter}')

    expect(
      screen.getByRole('textbox', { name: 'Таблица блока 1: строка 2, столбец 1' }),
    ).toHaveFocus()
  })

  it('refuses a table the server would read back as text', () => {
    render(<Harness initial={[row(['', ''])]} />)

    expect(screen.getByText(/таблица пуста/i)).toBeInTheDocument()
  })
})
