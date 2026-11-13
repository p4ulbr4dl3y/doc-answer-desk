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

  it('says search is updating without offering a second trigger', () => {
    render(
      <ReviewPanel pages={[correction(4, [])]} corrected={1} onGoToPage={() => {}} reindexing />,
    )

    expect(screen.getByRole('status')).toHaveTextContent('Обновляю поиск…')
    expect(
      screen.queryByRole('button', { name: /Пересобрать|Пересобираю/ }),
    ).not.toBeInTheDocument()
  })

  it('reports the fragments a rebuild wrote without a manual action', () => {
    render(
      <ReviewPanel
        pages={[correction(4, [])]}
        corrected={1}
        onGoToPage={() => {}}
        reindexed={24}
      />,
    )

    // A count the server confirmed, not an optimistic «готово».
    expect(document.querySelector('[data-review-reindexed]')).toHaveTextContent('фрагментов: 24')
    expect(
      screen.queryByRole('button', { name: /Пересобрать|Пересобираю/ }),
    ).not.toBeInTheDocument()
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

  it('does not print a rebuild count for a document nobody corrected', () => {
    render(<ReviewPanel pages={[correction(4, ['empty'])]} corrected={0} onGoToPage={() => {}} />)

    expect(document.querySelector('[data-review-reindexed]')).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: /Пересобрать|Пересобираю/ }),
    ).not.toBeInTheDocument()
  })
})

describe('ReviewPanel, the next page a person owes', () => {
  it('opens that page for correction in one act', async () => {
    const user = userEvent.setup()
    const onGoToPage = vi.fn()
    const onReview = vi.fn()
    render(
      <ReviewPanel
        pages={[correction(4, ['text'])]}
        corrected={0}
        onGoToPage={onGoToPage}
        next={4}
        onReview={onReview}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Проверить страницу 5' }))
    expect(onReview).toHaveBeenCalledWith(4)
    // The report did not jump the reader anywhere by itself: the caller moves and opens.
    expect(onGoToPage).not.toHaveBeenCalled()
  })

  it('shows no step while a draft is open, so it cannot cost the reader their page', () => {
    render(<ReviewPanel pages={[correction(4, ['text'])]} corrected={0} onGoToPage={() => {}} />)
    expect(screen.queryByRole('button', { name: /Проверить страницу/ })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Показать' })).toBeInTheDocument()
  })
})
