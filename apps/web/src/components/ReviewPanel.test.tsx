// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { CorrectionPage, Doubt } from '@/api/types'

import { ReviewPanel } from './ReviewPanel'

function correction(index: number, reasons: Doubt[] = [], revision = 0): CorrectionPage {
  return { index, reasons, words: reasons.join(' · '), note: '', revision }
}

describe('ReviewPanel', () => {
  it('says nothing about a document the server can read', () => {
    const { container } = render(<ReviewPanel pages={[]} corrected={0} onGoToPage={() => {}} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('counts the pages worth a look and hides the list until asked', () => {
    render(<ReviewPanel pages={[correction(4, ['empty'])]} corrected={0} onGoToPage={() => {}} />)
    expect(screen.getByText('1')).toBeInTheDocument()
    expect(screen.getByText(/страница стоит проверить/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Страница 5' })).not.toBeInTheDocument()
  })

  it('counts corrected pages without making them the subject', () => {
    render(<ReviewPanel pages={[correction(4, ['empty'])]} corrected={2} onGoToPage={() => {}} />)
    expect(document.getElementById('review-heading')).toHaveTextContent('исправлено 2 страницы')
  })

  it('names each reason once, with its own pages, and explains it once', async () => {
    const user = userEvent.setup()
    const pages = [correction(1, ['text']), correction(2, ['boxes'])]
    render(<ReviewPanel pages={pages} corrected={0} onGoToPage={() => {}} />)

    await user.click(screen.getByRole('button', { name: 'Показать' }))
    // The word appears as a group label and again in the legend, never per page.
    expect(screen.getAllByText('текст')).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Страница 2' })).toBeInTheDocument()
    expect(screen.getByText(/шапка или колонтитул несёт смысл/)).toBeInTheDocument()
  })

  it('moves the reader to the page they pick', async () => {
    const user = userEvent.setup()
    const onGoToPage = vi.fn()
    render(<ReviewPanel pages={[correction(4, ['empty'])]} corrected={0} onGoToPage={onGoToPage} />)

    await user.click(screen.getByRole('button', { name: 'Показать' }))
    await user.click(screen.getByRole('button', { name: 'Страница 5' }))
    expect(onGoToPage).toHaveBeenCalledWith(4)
  })

  it('does not offer a corrected page as work still to do', () => {
    const pages = [correction(4, ['empty']), correction(7, [], 2)]
    render(<ReviewPanel pages={pages} corrected={1} onGoToPage={() => {}} />)

    // The corrected page is in the payload so its revision can be reached; it is not a
    // reason to open the list, and it must not inflate «страниц стоит проверить».
    expect(screen.getByText(/страница стоит проверить/)).toBeInTheDocument()
    expect(screen.queryByText(/страниц стоит проверить/)).not.toBeInTheDocument()
  })

  it('reports corrected count without oxymoron when every doubtful page is done', () => {
    render(<ReviewPanel pages={[correction(7, [], 1)]} corrected={1} onGoToPage={() => {}} />)

    expect(document.getElementById('review-heading')).toHaveTextContent(
      'Разметка: исправлена 1 страница',
    )
    expect(screen.queryByText(/замечаний нет/)).not.toBeInTheDocument()
  })

  it('shows in-flight state and disables the button while rebuilding fragments', () => {
    render(
      <ReviewPanel
        pages={[correction(4, [])]}
        corrected={1}
        onGoToPage={() => {}}
        onReindex={() => {}}
        reindexing
      />,
    )

    const button = screen.getByRole('button', { name: 'Пересобираю…' })
    expect(button).toBeInTheDocument()
    expect(button).toBeDisabled()
  })

  it('offers to rebuild the fragments of a corrected document, and says what it wrote', async () => {
    const user = userEvent.setup()
    const onReindex = vi.fn()
    const { rerender } = render(
      <ReviewPanel
        pages={[correction(4, [])]}
        corrected={1}
        onGoToPage={() => {}}
        onReindex={onReindex}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Пересобрать фрагменты' }))
    expect(onReindex).toHaveBeenCalledTimes(1)

    rerender(
      <ReviewPanel
        pages={[correction(4, [])]}
        corrected={1}
        onGoToPage={() => {}}
        onReindex={onReindex}
        reindexed={24}
      />,
    )
    // A count the server confirmed, not an optimistic «готово».
    expect(document.querySelector('[data-review-reindexed]')).toHaveTextContent('фрагментов: 24')
  })

  it('declines the noun for the count instead of printing one form forever', () => {
    const { rerender } = render(
      <ReviewPanel
        pages={[correction(1, ['text']), correction(2, ['boxes'])]}
        corrected={0}
        onGoToPage={() => {}}
      />,
    )
    expect(screen.getByText(/страницы стоит проверить/)).toBeInTheDocument()

    rerender(
      <ReviewPanel
        pages={Array.from({ length: 21 }, (_, index) => correction(index, ['text']))}
        corrected={0}
        onGoToPage={() => {}}
      />,
    )
    expect(screen.getByText(/страница стоит проверить/)).toBeInTheDocument()

    rerender(<ReviewPanel pages={[]} corrected={5} onGoToPage={() => {}} />)
    expect(document.getElementById('review-heading')).toHaveTextContent(
      'Разметка: исправлено 5 страниц',
    )
  })

  it('does not offer to rebuild fragments of a document nobody corrected', () => {
    render(
      <ReviewPanel
        pages={[correction(4, ['empty'])]}
        corrected={0}
        onGoToPage={() => {}}
        onReindex={() => {}}
      />,
    )

    expect(screen.queryByRole('button', { name: 'Пересобрать фрагменты' })).not.toBeInTheDocument()
  })
})
