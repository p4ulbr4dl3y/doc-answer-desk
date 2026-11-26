// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { Answer } from './Answer'

// The escalation block reads the desk's list only where that list is already on screen, and
// the letter on demand; a component test says neither happened.
const desk = vi.hoisted(() => ({ ticket: undefined as unknown }))

vi.mock('@/api/qualityTickets', () => ({
  useQualityTicket: () => ({ data: desk.ticket }),
  useQualityTickets: () => ({ data: undefined }),
}))

vi.mock('@tanstack/react-router', () => ({
  Link: ({
    to,
    params,
    children,
  }: {
    to: string
    params?: Record<string, string>
    children: React.ReactNode
  }) => <a href={params ? to.replace('$documentId', params.documentId ?? '') : to}>{children}</a>,
}))

const me = vi.hoisted(() => ({ scopes: [] as string[] }))

vi.mock('@/api/queries', () => ({
  can: (who: { scopes: string[] } | undefined, scope: string) =>
    Boolean(who?.scopes.some((value) => value === '*' || value === scope)),
  useMe: () => ({ data: { kind: 'token', scopes: me.scopes } }),
}))

function resolvedTicket() {
  return {
    id: 'sk-0003',
    number: 'СК-0003',
    status: 'resolved',
    topic: 'Срок согласования нестандартного SLA',
    question: 'Каков срок согласования нестандартного SLA?',
    assistant_note: 'В базе знаний нет правила.',
    session_id: 'sess-1',
    dialogue: [],
    created_by: 'token:employee',
    created_at: '2026-11-26T10:00:00Z',
    email_to: 'quality-desk@softline.example',
    email_subject: '[Служба качества №СК-0003] Срок согласования',
    email_body: 'Тема: Срок согласования\nВопрос сотрудника...',
    email_delivery: 'outbox',
    specialist_answer: 'Нестандартный SLA согласуется за три рабочих дня.',
    regulation_document_id: 'reg-tech',
    regulation_title: 'Регламент ТехД — Разъяснение №СК-0003',
    section_ref: 'Раздел 6, п. 6.8',
    ruling_document_id: 'ruling-doc',
    resolved_by: 'token:quality',
    resolved_at: '2026-11-26T12:00:00Z',
  }
}

describe('Answer quality-loop capabilities', () => {
  beforeEach(() => {
    desk.ticket = undefined
    me.scopes = []
  })

  it('offers the choices of a clarifying turn as one tap each', async () => {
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

    // The heading names what the reader has to do, not the object they are looking at.
    expect(screen.getByRole('heading', { name: 'Нужно уточнение' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Скопировать ответ' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Дирекции ИБ' }))
    expect(onSelectOption).toHaveBeenCalledWith('Дирекции ИБ')
  })

  it('does not offer a deep-search button or copy action once a ticket is escalated', () => {
    render(
      <Answer
        text="В действующих регламентах нет ответа на этот вопрос."
        citations={[]}
        documents={new Map()}
        onSelect={() => {}}
        refused
        canEscalate
        onEscalate={() => {}}
        decision="escalate"
        ticketId="sk-0003"
        ticketNumber="СК-0003"
      />,
    )

    expect(screen.queryByRole('button', { name: 'Спросить глубже' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Скопировать ответ' })).toBeNull()
  })

  it('names the ticket once and points at the desk, not at a second copy of the number', () => {
    render(
      <Answer
        text="В действующих регламентах нет информации по данному вопросу."
        citations={[]}
        documents={new Map()}
        onSelect={() => {}}
        refused
        decision="escalate"
        ticketId=""
        ticketNumber="СК-20261126-0001"
        ticketEmailTo="quality-desk@softline.example"
        ticketEmailSubject="[СК-20261126-0001] Запрос по теме SLA"
      />,
    )

    expect(screen.getByRole('heading', { name: 'Передано в Службу качества' })).toBeInTheDocument()
    // The number carries its own sign and is printed once: a badge and a sentence spelled
    // the same address twice.
    expect(screen.getAllByText('№СК-20261126-0001')).toHaveLength(1)
    // The line under the number is about the ticket; the verdict «нет в регламентах» was
    // already said by the refusal above it, and a block that repeats it prints the refusal
    // twice in one turn.
    expect(screen.getByText(/Разъяснение появится в базе знаний/)).toBeInTheDocument()
    // The reader asked the question; they do not hold the desk's right, so the queue is not
    // offered to them — a link to a refusal is worse than no link.
    expect(screen.queryByRole('link', { name: 'Очередь Службы качества' })).toBeNull()
  })

  it('shows the published ruling to the reader who asked, without a specialist key', () => {
    desk.ticket = resolvedTicket()

    render(
      <Answer
        text="В действующих регламентах нет ответа на этот вопрос."
        citations={[]}
        documents={new Map()}
        onSelect={() => {}}
        refused
        decision="escalate"
        ticketId="sk-0003"
        ticketNumber="СК-0003"
      />,
    )

    expect(screen.getByText('В базе знаний')).toBeInTheDocument()
    expect(
      screen.getByText('Нестандартный SLA согласуется за три рабочих дня.'),
    ).toBeInTheDocument()
    // The regulation is named without the ruling's own tail: the number is already on
    // this block, one line above.
    expect(screen.getByText(/Регламент ТехД · Раздел 6, п. 6.8/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Открыть разъяснение в корпусе' })).toHaveAttribute(
      'href',
      '/corpus/ruling-doc',
    )
    // The letter exists in the ticket, so it can be opened; the body is folded away.
    expect(screen.getByRole('button', { name: /Письмо в Службу качества/ })).toBeInTheDocument()
    expect(screen.queryByText(/Вопрос сотрудника/)).toBeNull()
  })

  it('offers the queue to a specialist who can actually open it', () => {
    me.scopes = ['ask', 'feedback:read']

    render(
      <Answer
        text="Ответа нет."
        citations={[]}
        documents={new Map()}
        onSelect={() => {}}
        refused
        decision="escalate"
        ticketId="sk-0003"
        ticketNumber="СК-0003"
      />,
    )

    expect(screen.getByRole('link', { name: 'Очередь Службы качества' })).toHaveAttribute(
      'href',
      '/quality',
    )
  })
})
