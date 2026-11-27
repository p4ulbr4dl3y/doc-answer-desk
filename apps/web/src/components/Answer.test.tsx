// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { Citation } from '@/api/types'

import { Answer } from './Answer'

const CITATION: Citation = {
  document_id: 'doc-1',
  chunk_id: 'chunk-1',
  claim: 'Оплата в течение 30 дней.',
  document_title: 'Счёт',
  file_label: 'счёт.pdf',
  page_count: 1,
  page_from: 2,
  page_to: 2,
  snippet: 'оплата в течение 30 дней',
  snippet_plain: 'оплата в течение 30 дней',
  source: 'upload:счёт.pdf',
  block_ids: [],
  evidence_empty: false,
  evidence_spans: [],
  evidence_terms: [],
  evidence_trivial: false,
  highlight_terms: [],
}

const DOCUMENTS = new Map([['doc-1', { title: 'Счёт', missing: false }]])

describe('Answer', () => {
  it('renders server-laid-out citation pieces as clickable numbered badges', async () => {
    const onSelect = vi.fn()
    render(
      <Answer
        text="Оплата в течение 30 дней [chunk-1]."
        body={[
          { kind: 'text', text: 'Оплата в течение 30 дней ' },
          { kind: 'citation', number: 1 },
          { kind: 'text', text: '.' },
        ]}
        citations={[CITATION]}
        documents={DOCUMENTS}
        onSelect={onSelect}
      />,
    )

    expect(screen.getByText(/Оплата в течение 30 дней/)).toBeInTheDocument()
    expect(screen.queryByText(/chunk-1/)).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Открыть источник 1' }))
    expect(onSelect).toHaveBeenCalledWith(CITATION)
  })

  it('prints one row for two passages of one page, with both numbers', () => {
    // Two chunks of one page are one place in one document. Two rows — «1 Счёт, стр. 3» and
    // «2 Счёт, стр. 3» — read as two sources that happen to be the same, and a copied answer
    // listed the address twice.
    const second: Citation = { ...CITATION, chunk_id: 'chunk-2', snippet: 'срок оплаты' }
    render(
      <Answer
        text="Ответ."
        citations={[CITATION, second]}
        documents={DOCUMENTS}
        onSelect={() => undefined}
      />,
    )

    const rows = screen.getAllByRole('button', { name: /Счёт/ })
    expect(rows).toHaveLength(1)
    expect(rows[0]).toHaveTextContent('1, 2')
  })

  it('keeps two pages of one document as two rows', () => {
    const other: Citation = { ...CITATION, chunk_id: 'chunk-3', page_from: 7, page_to: 7 }
    render(
      <Answer
        text="Ответ."
        citations={[CITATION, other]}
        documents={DOCUMENTS}
        onSelect={() => undefined}
      />,
    )

    expect(screen.getAllByRole('button', { name: /Счёт/ })).toHaveLength(2)
  })

  it('keeps two adjacent markers apart instead of merging them into one', () => {
    const second: Citation = {
      ...CITATION,
      chunk_id: 'chunk-2',
      page_from: 5,
      page_to: 5,
      snippet: 'момент',
    }

    render(
      <Answer
        text="аннулируется [chunk-1][chunk-2]."
        body={[
          { kind: 'text', text: 'аннулируется ' },
          { kind: 'citation', number: 1 },
          { kind: 'citation', number: 2 },
          { kind: 'text', text: '.' },
        ]}
        citations={[CITATION, second]}
        documents={DOCUMENTS}
        onSelect={() => undefined}
      />,
    )

    const [first, next] = screen.getAllByRole('button', { name: /Открыть источник/ })
    // "1 2" is one run of two sources; each chip and its punctuation stay together.
    expect(first).toHaveTextContent('1')
    expect(next).toHaveTextContent('2')
    const run = first?.closest('.cite-run')
    expect(first?.parentElement).toHaveClass('cite-item')
    expect(next?.parentElement).toHaveClass('cite-item')
    expect(first?.parentElement?.parentElement).toBe(run)
    expect(next?.parentElement?.parentElement).toBe(run)
    // The soft break is between citation items, not inside one: punctuation stays attached
    // to its marker and a long run can wrap without widening the answer column.
    expect(run).toHaveTextContent('12.')
    expect(run?.querySelectorAll('wbr')).toHaveLength(1)
  })

  it('says the answer may be incomplete when the answerer saw a cut fragment', () => {
    render(
      <Answer
        text="Условия поставки"
        citations={[]}
        documents={new Map()}
        onSelect={() => undefined}
        fragmentsCut
      />,
    )

    expect(screen.getByText(/Показана часть документа/)).toBeInTheDocument()
  })

  it('says plainly when the documents do not answer the question', () => {
    render(
      <Answer
        text="В документах нет сведений об этом."
        citations={[]}
        documents={new Map()}
        onSelect={() => undefined}
        refused
      />,
    )

    // The heading carries the state; the answerer's own refusal is the fact under it. A
    // second sentence saying the same thing is the noise this used to print twice.
    expect(screen.getByRole('heading', { name: 'Ответа нет' })).toBeInTheDocument()
    expect(screen.getByText('В документах нет сведений об этом.')).toBeInTheDocument()
    expect(screen.queryByText('В регламентах ответа нет — передаю в Службу качества.')).not.toBeInTheDocument()
  })

  it('falls back to its own sentence when the answerer refused without words', () => {
    render(
      <Answer text="" citations={[]} documents={new Map()} onSelect={() => undefined} refused />,
    )
    expect(screen.getByText('В регламентах ответа нет — передаю в Службу качества.')).toBeInTheDocument()
  })

  it('offers the deeper pass inside the refusal, and only where it exists', async () => {
    const onEscalate = vi.fn()
    const props = {
      text: 'В документах нет сведений об этом.',
      citations: [],
      documents: new Map(),
      onSelect: () => undefined,
      refused: true,
      canEscalate: true,
      onEscalate,
    }
    const { rerender } = render(<Answer {...props} />)
    await userEvent.click(screen.getByRole('button', { name: 'Глубокий поиск' }))
    expect(onEscalate).toHaveBeenCalledTimes(1)
    // The sentence beside the button is the price, not a second name for the action.
    expect(screen.getByText('Только после отказа.')).toBeInTheDocument()

    rerender(<Answer {...props} canEscalate={false} />)
    expect(screen.queryByRole('button', { name: 'Глубокий поиск' })).not.toBeInTheDocument()
  })

  it('names the second pass, folds its refusal and offers a retry instead of a second door', async () => {
    const onRetry = vi.fn()
    render(
      <Answer
        text="В приложениях срока тоже нет."
        citations={[]}
        documents={new Map()}
        onSelect={() => undefined}
        refused
        canEscalate
        onEscalate={() => undefined}
        onRetry={onRetry}
        escalation={{
          answerer: 'deep',
          outcome: 'refused',
          first_refusal: 'В документах нет сведений об этом.',
          prior_chunks: 6,
          seconds: 61,
          error: '',
        }}
      />,
    )

    expect(screen.getByText('Глубокий поиск · 61 с')).toBeInTheDocument()
    // The first refusal is not a second answer to expand: the deep verdict and its price
    // are the facts the reader needs, and the retry stays beside them.
    expect(
      screen.queryByRole('button', { name: /Первый проход ответил отказом/ }),
    ).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(onRetry).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('button', { name: 'Глубокий поиск' })).not.toBeInTheDocument()
  })

  it('says a deep pass did not finish instead of printing the first refusal twice', () => {
    render(
      <Answer
        text="В документах нет сведений об этом."
        citations={[]}
        documents={new Map()}
        onSelect={() => undefined}
        refused
        onRetry={() => undefined}
        escalation={{
          answerer: 'deep',
          outcome: 'failed',
          first_refusal: '',
          prior_chunks: 40,
          seconds: 120,
          error: 'TimeoutError after 120s',
        }}
      />,
    )

    expect(screen.getByText('Глубокий поиск не дошёл до конца.')).toBeInTheDocument()
    expect(screen.queryByText(/TimeoutError/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeInTheDocument()
  })

  it('does not print a page number for a one-page document', () => {
    render(
      <Answer
        text="Ответ без ссылки."
        citations={[CITATION]}
        documents={new Map([['doc-1', { title: 'Счёт', missing: false, pages: 1 }]])}
        onSelect={() => undefined}
      />,
    )

    expect(screen.getAllByText('Счёт').length).toBeGreaterThan(0)
    expect(screen.queryByText(/стр\./)).not.toBeInTheDocument()
  })

  it('prints the page when the document has several', () => {
    render(
      <Answer
        text="Ответ без ссылки."
        citations={[CITATION]}
        documents={new Map([['doc-1', { title: 'Счёт', missing: false, pages: 8 }]])}
        onSelect={() => undefined}
      />,
    )

    expect(screen.getAllByText('стр. 3').length).toBeGreaterThan(0)
  })

  it('does not open a document that is no longer in the corpus', () => {
    const onSelect = vi.fn()
    render(
      <Answer
        text="Ответ без ссылки."
        citations={[CITATION]}
        documents={new Map([['doc-1', { title: null, missing: true }]])}
        onSelect={onSelect}
      />,
    )

    expect(screen.getByText('Документ больше недоступен')).toBeInTheDocument()
    expect(screen.getByText('Документ больше недоступен').closest('div')).toHaveClass(
      'text-ink-faint',
    )
    expect(screen.getByText('Документ больше недоступен').closest('div')).not.toHaveClass(
      'border-marker',
    )
    expect(screen.queryByRole('button', { name: /Счёт/ })).not.toBeInTheDocument()
    expect(onSelect).not.toHaveBeenCalled()
  })

  it('marks the source the panel is showing as the current row', () => {
    const second: Citation = { ...CITATION, chunk_id: 'chunk-2', page_from: 5 }
    render(
      <Answer
        text="Оплата в течение 30 дней [chunk-1]. Отсрочка даётся на месяц [chunk-2]."
        citations={[CITATION, second]}
        documents={DOCUMENTS}
        onSelect={vi.fn()}
        activeKeys={new Set(['doc-1:5:2'])}
      />,
    )
    const rows = screen.getAllByRole('button', { name: /Счёт/ })
    expect(rows[1]).toHaveAttribute('aria-current', 'true')
    expect(rows[0]).not.toHaveAttribute('aria-current')
  })

  it('caps and wraps a long list of grouped citation numbers on one row', () => {
    const many = Array.from({ length: 20 }, (_, i) => ({
      ...CITATION,
      chunk_id: `chunk-${i + 1}`,
    }))
    render(
      <Answer
        text="Ответ со множеством ссылок."
        citations={many}
        documents={DOCUMENTS}
        onSelect={vi.fn()}
      />,
    )
    const badge = screen.getByText(
      '1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20',
    )
    expect(badge).toHaveClass('max-w-28', 'wrap-anywhere', 'whitespace-normal')
  })

  it('allows the answer heading row to wrap without clipping deep search metadata', () => {
    render(
      <Answer
        text="Нет данных."
        citations={[]}
        documents={DOCUMENTS}
        onSelect={vi.fn()}
        refused
        ts="2026-11-01T08:31:00Z"
        escalation={{
          answerer: 'deep',
          error: '',
          first_refusal: 'Нет ответа',
          outcome: 'failed',
          prior_chunks: 2,
          seconds: 46,
        }}
      />,
    )
    const heading = screen.getByRole('heading', { name: 'Ответа нет' })
    expect(heading).toHaveClass('shrink-0')
    expect(heading.parentElement).toHaveClass('flex-wrap')
  })
})
