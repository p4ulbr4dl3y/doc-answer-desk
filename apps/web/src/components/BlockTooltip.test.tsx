// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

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

const PARSED_TABLES: PageBlock['tables'] = [
  {
    has_header: false,
    column_aligns: [],
    column_kinds: [],
    total_rows: [],
    slack_column: null,
    rows: [
      {
        cells: [
          { text: '№', colspan: 1, rowspan: 1, header: false, numeric: false },
          { text: 'Продукт', colspan: 1, rowspan: 1, header: false, numeric: false },
        ],
      },
      {
        cells: [
          { text: '1', colspan: 1, rowspan: 1, header: false, numeric: false },
          { text: 'Сыр', colspan: 1, rowspan: 1, header: false, numeric: false },
        ],
      },
    ],
  },
]

/**
 * An eight-column estimate: the table D8 was measured on. Its `min-content` — the widest
 * cell of every column, summed — is what decides between a grid and a word per line.
 */
const ESTIMATE: PageBlock['tables'] = [
  {
    has_header: false,
    column_aligns: [],
    column_kinds: [],
    total_rows: [],
    slack_column: null,
    rows: [
      [
        '№',
        'Наименование работ',
        'Ед.',
        'Кол-во',
        'Цена, руб.',
        'Сумма, руб.',
        'НДС, руб.',
        'Итого',
      ],
      ['1', 'Демонтаж перегородок', 'м²', '128', '1 200', '153 600', '30 720', '184 320'],
      ['2', 'Устройство стяжки', 'м²', '128', '', '', '', ''],
    ].map((texts) => ({
      cells: texts.map((text) => ({
        text,
        colspan: 1,
        rowspan: 1,
        header: false,
        numeric: false,
      })),
    })),
  },
]

afterEach(() => {
  vi.restoreAllMocks()
})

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
    render(
      <BlockTooltip
        block={tableBlock([
          {
            has_header: false,
            column_aligns: [],
            column_kinds: [],
            total_rows: [],
            slack_column: null,
            rows: [],
          },
        ])}
        at={{ x: 10, y: 10 }}
      />,
    )
    const tooltip = screen.getByRole('tooltip')
    expect(tooltip.querySelector('table')).toBeNull()
    expect(tooltip).toHaveTextContent('Аренда')
  })

  it('keeps a paragraph as text with the narrow width', () => {
    const block: PageBlock = {
      block_id: 'p1',
      kind: 'paragraph',
      tight: false,
      type: 'text',
      text: 'Оплата в течение 30 дней',
      text_plain: 'Оплата в течение 30 дней',
      bbox: [100, 200, 300, 500],
      tables: [],
    }
    render(<BlockTooltip block={block} at={{ x: 10, y: 10 }} />)
    const tooltip = screen.getByRole('tooltip')
    expect(tooltip.querySelector('table')).toBeNull()
    expect(tooltip.className).toContain('max-w-sm')
    expect(tooltip.className).not.toContain('max-w-[min(92vw,36rem)]')
  })

  it('counts the columns of an eight-column estimate in its own label', () => {
    // The label is where a reader learns the shape of the table before looking at it.
    render(<BlockTooltip block={tableBlock(ESTIMATE)} at={{ x: 10, y: 10 }} />)
    // Two things make `container` the wrong place to look: the tooltip is a portal, so it is
    // not inside the render container, and `plural` splits the label across elements. The
    // text of the document is read as a whole instead.
    expect(document.body.textContent).toContain('8 колонок')
    // Two body rows and not three: `hasHeaderRow` reads the first row as a heading by what it
    // says (`Цена, руб.` over numbers), even though no cell is flagged `header`. The label
    // counts body rows, so the heading is not one of them.
    expect(document.body.textContent).toContain('2 строки')
  })

  it('draws the eight-column estimate as records when the box cannot hold the grid', async () => {
    // D8: `repeat(N, 1fr)` split the box evenly, so eight columns got 69 px each against
    // 130 px of text and the values ran over each other. The preview must not draw a grid it
    // cannot fit — it becomes one record per row.
    vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(900)
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(560)
    render(<BlockTooltip block={tableBlock(ESTIMATE)} at={{ x: 10, y: 10 }} />)

    // A portal again: the preview lives in the document, not in the render container.
    await vi.waitFor(() => {
      expect(document.querySelector('[data-mode]')?.getAttribute('data-mode')).toBe('pairs')
    })
    // One record per row, not one per cell: the heading is a name, not a record, so the two
    // body rows are two cards.
    expect(document.querySelectorAll('dl > div')).toHaveLength(2)
  })
})
