// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { Page, PageBlock } from '@/api/types'
import { doubtsOf } from '@/lib/review'

import { ReviewPanel } from './ReviewPanel'

function block(overrides: Partial<PageBlock> = {}): PageBlock {
  return {
    block_id: overrides.block_id ?? 'b',
    type: overrides.type ?? 'text',
    text: overrides.text ?? 'строка',
    bbox: overrides.bbox ?? [100, 100, 900, 160],
    tables: [],
  }
}

function page(blocks: PageBlock[], index: number): Page {
  return { index, width: 1000, height: 1000, blocks }
}

/** Three lines with gaps: the cut separates them, the page is fine. */
function clean(index: number): Page {
  return page(
    [0, 1, 2].map((row) =>
      block({ block_id: `${index}-${row}`, bbox: [100, 100 + row * 120, 900, 160 + row * 120] }),
    ),
    index,
  )
}

const LONG_HEADER = 'я'.repeat(130)

describe('ReviewPanel', () => {
  it('says nothing about a document it can read', () => {
    const { container } = render(
      <ReviewPanel doubts={doubtsOf([clean(0), clean(1)])} onGoToPage={() => {}} />,
    )
    expect(container).toBeEmptyDOMElement()
  })

  it('counts the pages worth a look and hides the list until asked', () => {
    render(<ReviewPanel doubts={doubtsOf([clean(0), page([], 4)])} onGoToPage={() => {}} />)
    expect(screen.getByText('1')).toBeInTheDocument()
    expect(screen.getByText(/страница стоит проверить/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Страница 5' })).not.toBeInTheDocument()
  })

  it('names each reason once, with its own pages, and explains it once', async () => {
    const user = userEvent.setup()
    const dirty = [
      page([block({ type: 'header', text: LONG_HEADER }), ...clean(1).blocks], 1),
      page([block({ bbox: undefined }), ...clean(2).blocks], 2),
    ]
    render(<ReviewPanel doubts={doubtsOf([clean(0), ...dirty])} onGoToPage={() => {}} />)

    await user.click(screen.getByRole('button', { name: 'Показать' }))
    // The word appears as a group label and again in the legend, never per page.
    expect(screen.getAllByText('текст')).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Страница 2' })).toBeInTheDocument()
    expect(screen.getByText(/шапка или колонтитул несёт смысл/)).toBeInTheDocument()
  })

  it('moves the reader to the page they pick', async () => {
    const user = userEvent.setup()
    const onGoToPage = vi.fn()
    render(<ReviewPanel doubts={doubtsOf([clean(0), page([], 4)])} onGoToPage={onGoToPage} />)

    await user.click(screen.getByRole('button', { name: 'Показать' }))
    await user.click(screen.getByRole('button', { name: 'Страница 5' }))
    expect(onGoToPage).toHaveBeenCalledWith(4)
  })
})
