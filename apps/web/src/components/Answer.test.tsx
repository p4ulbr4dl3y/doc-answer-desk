// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { Citation } from '@/api/types'

import { Answer } from './Answer'

const CITATION: Citation = {
  document_id: 'doc-1',
  chunk_id: 'chunk-1',
  page_from: 2,
  page_to: 2,
  snippet: 'оплата в течение 30 дней',
  source: 'upload:счёт.pdf',
  block_ids: [],
}

const DOCUMENTS = new Map([['doc-1', { title: 'Счёт', missing: false }]])

describe('Answer', () => {
  it('turns a chunk marker into a numbered citation that opens the source', async () => {
    const onSelect = vi.fn()
    render(
      <Answer
        text="Оплата в течение 30 дней [chunk-1]."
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

  it('says the answer may be incomplete when the answerer saw a cut fragment', () => {
    render(
      <Answer
        text="(обрезано) Условия поставки"
        citations={[]}
        documents={new Map()}
        onSelect={() => undefined}
      />,
    )

    expect(screen.getByText(/ответ может быть неполным/)).toBeInTheDocument()
  })

  it('takes the answerer word for a cut answer instead of reading the text', () => {
    render(
      <Answer
        text="Условия поставки"
        citations={[]}
        documents={new Map()}
        onSelect={() => undefined}
        truncated
      />,
    )

    expect(screen.getByText(/ответ может быть неполным/)).toBeInTheDocument()
  })

  it('trusts a typed flag that says the answer was not cut', () => {
    render(
      <Answer
        text="(обрезано) Условия поставки"
        citations={[]}
        documents={new Map()}
        onSelect={() => undefined}
        truncated={false}
      />,
    )

    expect(screen.queryByText(/ответ может быть неполным/)).not.toBeInTheDocument()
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

    expect(screen.getByText('По этим документам ответа на вопрос нет.')).toBeInTheDocument()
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
    expect(screen.queryByRole('button', { name: /Счёт/ })).not.toBeInTheDocument()
    expect(onSelect).not.toHaveBeenCalled()
  })
})
