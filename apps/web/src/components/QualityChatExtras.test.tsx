// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { Answer } from './Answer'

describe('Answer quality-loop capabilities', () => {
  it('renders interactive clarify option pills and triggers onSelectOption', async () => {
    const user = userEvent.setup()
    const onSelectOption = vi.fn()

    render(
      <Answer
        text="Уточните, к какому подразделению относится проект:"
        body={[{ kind: 'text', text: 'Уточните, к какому подразделению относится проект:' }]}
        citations={[]}
        documents={new Map()}
        onSelect={() => {}}
        decision="clarify"
        clarifyOptions={['Технические дирекции', 'Дирекции ИБ', 'ДБРЦТ']}
        onSelectOption={onSelectOption}
      />,
    )

    expect(screen.getByRole('heading', { name: 'Уточнение' })).toBeInTheDocument()
    const optionBtn = screen.getByRole('button', { name: 'Дирекции ИБ' })
    await user.click(optionBtn)
    expect(onSelectOption).toHaveBeenCalledWith('Дирекции ИБ')
  })

  it('renders escalation ticket card with email destination and link to quality desk', () => {
    render(
      <Answer
        text="В действующих регламентах нет информации по данному вопросу."
        citations={[]}
        documents={new Map()}
        onSelect={() => {}}
        refused
        decision="escalate"
        ticketId="tkt-123"
        ticketNumber="СК-20261126-0001"
        ticketEmailTo="quality-desk@softline.example"
        ticketEmailSubject="[СК-20261126-0001] Запрос по теме SLA"
      />,
    )

    expect(screen.getByRole('heading', { name: 'Эскалация в Службу качества' })).toBeInTheDocument()
    expect(screen.getByText('Запрос автоматически передан в Службу качества')).toBeInTheDocument()
    expect(screen.getByText(/quality-desk@softline\.example/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Панель Службы качества/ })).toHaveAttribute(
      'href',
      '/quality',
    )
  })
})
