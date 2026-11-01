// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { Citation } from '@/api/types'

import { storedSteps } from '@/lib/steps'

import { LiveSteps } from './LiveSteps'

const CITATION: Citation = {
  document_id: 'doc-1',
  chunk_id: 'chunk-1',
  page_from: 3,
  page_to: 3,
  snippet: 'оплата в течение 30 дней',
  source: 'upload:договор.pdf',
  block_ids: [],
}

describe('LiveSteps', () => {
  it('says what it is doing before the first step is known', () => {
    render(<LiveSteps steps={[]} pending />)

    expect(screen.getByText('Ищу в документах…')).toBeInTheDocument()
  })

  it('shows a running turn open, with the fragment count of each step', () => {
    render(
      <LiveSteps
        pending
        steps={[
          {
            step: 1,
            kind: 'retrieve',
            query: 'оплата',
            hits: [CITATION],
            durationMs: 900,
          },
          { step: 2, kind: 'generate', query: '', hits: [], durationMs: 0 },
        ]}
      />,
    )

    expect(screen.getByText('Поиск по документам')).toBeInTheDocument()
    expect(screen.getByText('«оплата»')).toBeInTheDocument()
    expect(screen.getByText('1 фрагмент')).toBeInTheDocument()
    expect(screen.getByText('Формулировка ответа')).toBeInTheDocument()
    expect(screen.getByText('формулирую ответ')).toBeInTheDocument()
  })

  it('folds a finished turn into one line and expands to the fragments it looked at', async () => {
    const onSelect = vi.fn()
    render(
      <LiveSteps
        onSelect={onSelect}
        steps={[
          { step: 1, kind: 'tool_search', query: 'оплата', hits: [CITATION], durationMs: 2400 },
        ]}
      />,
    )

    expect(screen.queryByText('Поиск по документам')).not.toBeInTheDocument()
    const summary = screen.getByRole('button', { name: /Проверено 1 фрагмент в 1 шаг/ })
    expect(summary).toHaveTextContent('2,4 с')

    await userEvent.click(summary)
    expect(screen.getByText('Поиск по документам')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Показать' }))
    expect(screen.getByText('оплата в течение 30 дней')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /оплата в течение 30 дней/ }))
    expect(onSelect).toHaveBeenCalledWith(CITATION)
  })

  it('shows a stored step by its count when the fragments were not kept', async () => {
    render(<LiveSteps steps={storedSteps([{ step: 1, kind: 'retrieve', query: '', hits: 6 }])} />)

    const summary = screen.getByRole('button', { name: /Проверено 6 фрагментов в 1 шаг/ })
    await userEvent.click(summary)

    expect(screen.getByText('6 фрагментов')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Показать' })).not.toBeInTheDocument()
  })

  it('names an unknown step kind in words rather than printing its token', async () => {
    render(<LiveSteps pending steps={[{ step: 1, kind: 'mystery', query: '', hits: [] }]} />)

    expect(screen.getByText('Работа с документами')).toBeInTheDocument()
    expect(screen.queryByText('mystery')).not.toBeInTheDocument()
  })
})
