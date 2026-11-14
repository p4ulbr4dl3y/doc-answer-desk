// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { PageBlock } from '@/api/types'
import { BlockTooltip } from './BlockTooltip'

function tableBlock(tables: PageBlock['tables']): PageBlock {
  return {
    block_id: 't1',
    type: 'table',
    text: '<table><tr><td>Аренда</td><td>120 000</td></tr></table>',
    text_plain: 'Аренда · 120 000',
    bbox: [100, 200, 900, 500],
    tables,
  } as PageBlock
}

const PARSED_TABLES = [
  {
    rows: [
      {
        cells: [
          { text: '№', colspan: 1, rowspan: 1, header: false },
          { text: 'Продукт', colspan: 1, rowspan: 1, header: false },
        ],
      },
      {
        cells: [
          { text: '1', colspan: 1, rowspan: 1, header: false },
          { text: 'Сыр', colspan: 1, rowspan: 1, header: false },
        ],
      },
    ],
  },
]

describe('BlockTooltip', () => {
  it('renders a parsed table block as a grid, not as plain text', () => {
    render(<BlockTooltip block={tableBlock(PARSED_TABLES)} at={{ x: 10, y: 10 }} />)
    const tooltip = screen.getByRole('tooltip')
    expect(tooltip.querySelector('[role="table"]')).not.toBeNull()
    expect(tooltip).not.toHaveTextContent('|')
    expect(tooltip).toHaveTextContent('2 колонки · 1 строка')
  })

  it('keeps an unparsed table block as text', () => {
    render(<BlockTooltip block={tableBlock([])} at={{ x: 10, y: 10 }} />)
    const tooltip = screen.getByRole('tooltip')
    expect(tooltip.querySelector('table')).toBeNull()
    expect(tooltip).toHaveTextContent('Аренда')
  })

  it('treats a table with no rows as text, not as an empty grid', () => {
    render(<BlockTooltip block={tableBlock([{ rows: [] }])} at={{ x: 10, y: 10 }} />)
    const tooltip = screen.getByRole('tooltip')
    expect(tooltip.querySelector('table')).toBeNull()
    expect(tooltip).toHaveTextContent('Аренда')
  })

  it('keeps a paragraph as text with the narrow width', () => {
    const block = {
      block_id: 'p1',
      type: 'text',
      text: 'Оплата в течение 30 дней',
      text_plain: 'Оплата в течение 30 дней',
      bbox: [100, 200, 300, 500],
      tables: [],
    } as PageBlock
    render(<BlockTooltip block={block} at={{ x: 10, y: 10 }} />)
    const tooltip = screen.getByRole('tooltip')
    expect(tooltip.querySelector('table')).toBeNull()
    expect(tooltip.className).toContain('max-w-sm')
    expect(tooltip.className).not.toContain('max-w-[min(92vw,36rem)]')
  })
})
