// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { DocumentInfo, MeResponse, QualityTicket } from '@/api/types'
import { QualityDeskScreen } from '@/routes/QualityDeskScreen'

const hooks = vi.hoisted(() => ({
  useMe: vi.fn(),
  useDocuments: vi.fn(),
  useQualityTickets: vi.fn(),
  useResolveQualityTicket: vi.fn(),
  useQualityTicketDialogue: vi.fn(),
}))

vi.mock('@/api/queries', () => ({
  can: (me: MeResponse | undefined, scope: string) =>
    Boolean(me?.scopes.some((value) => value === '*' || value === scope)),
  useMe: hooks.useMe,
  useDocuments: hooks.useDocuments,
}))

vi.mock('@/api/qualityTickets', () => ({
  listQualityTickets: vi.fn(),
  getQualityTicket: vi.fn(),
  useQualityTickets: hooks.useQualityTickets,
  useResolveQualityTicket: hooks.useResolveQualityTicket,
  useQualityTicketDialogue: hooks.useQualityTicketDialogue,
}))

// The export is a request with the token (`routes/quality/SftExport`), not an `<a href>`:
// the module it fetches is mocked here because this suite is about the screen, not bytes.
vi.mock('@/api/client', () => ({ client: {}, send: vi.fn() }))

const navigate = vi.fn()
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigate,
}))

vi.mock('@/hooks/usePageTitle', () => ({ usePageTitle: () => {} }))

const SPECIALIST: MeResponse = {
  kind: 'token',
  scopes: ['ask', 'feedback:read', 'ingest'],
}

const READER: MeResponse = {
  kind: 'token',
  scopes: ['ask'],
}

const AUDITOR: MeResponse = {
  kind: 'token',
  scopes: ['ask', 'feedback:read'],
}

function makeTicket(overrides: Partial<QualityTicket> = {}): QualityTicket {
  return {
    id: 'tkt-001',
    number: 'СК-20261126-0001',
    status: 'open',
    question: 'Каков срок согласования нестандартного SLA облачного провайдера?',
    topic: 'Срок согласования нестандартного SLA',
    session_id: 'sess-1',
    dialogue: [
      {
        role: 'user',
        text: 'Каков срок согласования нестандартного SLA облачного провайдера?',
      },
    ],
    assistant_note: 'В базе знаний не найдено регламента по облачным SLA.',
    email_to: 'quality-desk@softline.example',
    email_subject: '[СК-20261126-0001] Срок согласования нестандартного SLA',
    email_body: 'Тема: [СК-20261126-0001]\nВопрос сотрудника...',
    email_delivery: 'outbox',
    created_at: '2026-11-26T10:00:00Z',
    created_by: 'token:employee',
    specialist_answer: '',
    regulation_document_id: '',
    regulation_title: '',
    section_ref: '',
    ruling_document_id: '',
    resolved_at: '',
    resolved_by: '',
    ...overrides,
  }
}

function makeDoc(id: string, title: string): DocumentInfo {
  return {
    document_id: id,
    chunks: 68,
    content_hash: 'abc123',
    display_name: title,
    file_label: `${id}.docx`,
    heading: title,
    origin: 'connector',
    page_from: 1,
    page_to: 24,
    pages: 24,
    source: id,
    source_name: `${id}.docx`,
    title,
    title_source: 'ocr',
    attrs: {},
  }
}

function page(items: QualityTicket[], open: number, resolved: number) {
  return {
    isPending: false,
    isError: false,
    data: { items, open_count: open, resolved_count: resolved },
  }
}

describe('QualityDeskScreen', () => {
  const mutateAsync = vi.fn()

  beforeEach(() => {
    vi.clearAllMocks()
    hooks.useQualityTicketDialogue.mockReturnValue({
      data: undefined,
      isFetching: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    })
    hooks.useResolveQualityTicket.mockReturnValue({
      mutateAsync,
      isPending: false,
      isError: false,
      error: null,
    })
    hooks.useDocuments.mockReturnValue({
      data: {
        documents: [
          makeDoc('reg-tech', 'Регламент реализации проектов технических дирекций'),
          makeDoc('reg-ib', 'Регламент реализации проектов дирекций ИБ'),
        ],
      },
    })
  })

  it('denies access when the key cannot read tickets', () => {
    hooks.useMe.mockReturnValue({ isPending: false, data: READER })
    hooks.useQualityTickets.mockReturnValue(page([], 0, 0))

    render(<QualityDeskScreen />)
    expect(screen.getByRole('heading', { name: 'Раздел недоступен' })).toBeInTheDocument()
  })

  it('asks for no tickets at all when the key cannot read them', () => {
    hooks.useMe.mockReturnValue({ isPending: false, data: READER })
    hooks.useQualityTickets.mockReturnValue(page([], 0, 0))

    render(<QualityDeskScreen />)
    expect(hooks.useQualityTickets).toHaveBeenCalledWith(false, 'open')
    // The corpus is read under the same right: a screen nobody may see asks for nothing.
    expect(hooks.useDocuments).toHaveBeenCalledWith(undefined, 200, false)
  })

  it('prints the queue as a row of counts, one of them a chip', () => {
    hooks.useMe.mockReturnValue({ isPending: false, data: SPECIALIST })
    hooks.useQualityTickets.mockReturnValue(page([makeTicket()], 1, 1))

    render(<QualityDeskScreen />)
    expect(screen.getByRole('button', { name: /Все\s*2/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Ожидают\s*1/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(screen.getByRole('button', { name: /В базе знаний\s*1/ })).toBeInTheDocument()
    // The number is printed with its sign, as data: once in the queue row, once in the
    // inspector's title — and never a third time inside a sentence.
    expect(screen.getAllByText('№СК-20261126-0001')).toHaveLength(2)
  })

  it('allows a specialist to link a regulation and publish an answer into the KB', async () => {
    const user = userEvent.setup()
    hooks.useMe.mockReturnValue({ isPending: false, data: SPECIALIST })
    hooks.useQualityTickets.mockReturnValue(page([makeTicket()], 1, 1))
    mutateAsync.mockResolvedValueOnce({})

    render(<QualityDeskScreen />)

    expect(screen.getByRole('heading', { name: 'Служба качества' })).toBeInTheDocument()

    await user.click(screen.getByLabelText('Регламент, к которому привязано разъяснение'))
    await user.click(
      screen.getByRole('option', { name: 'Регламент реализации проектов технических дирекций' }),
    )
    await user.type(screen.getByPlaceholderText('Раздел 7, п. 7.4'), 'Раздел 6, п. 6.8')
    await user.type(
      screen.getByPlaceholderText(/Правило, по которому нужно отвечать/),
      'Нестандартный SLA согласуется руководителем практики в течение 3 рабочих дней.',
    )

    await user.click(screen.getByRole('button', { name: 'Опубликовать в базе знаний' }))

    expect(mutateAsync).toHaveBeenCalledWith({
      ticketId: 'tkt-001',
      body: {
        specialist_answer:
          'Нестандартный SLA согласуется руководителем практики в течение 3 рабочих дней.',
        regulation_document_id: 'reg-tech',
        regulation_title: 'Регламент реализации проектов технических дирекций',
        section_ref: 'Раздел 6, п. 6.8',
      },
    })
  })

  it('offers a resolving key that cannot write the ruling read-only', () => {
    hooks.useMe.mockReturnValue({ isPending: false, data: AUDITOR })
    hooks.useQualityTickets.mockReturnValue(page([makeTicket()], 1, 0))

    render(<QualityDeskScreen />)
    expect(screen.queryByRole('button', { name: 'Опубликовать в базе знаний' })).toBeNull()
    expect(screen.getByText(/право.*загрузки/i)).toBeInTheDocument()
  })

  it('reads the whole dialogue in place and never opens the employee chat', async () => {
    // The old link opened /chat/<session> with a live composer: a specialist could ask in
    // the employee's name. The transcript now unfolds in the ticket, read-only.
    hooks.useMe.mockReturnValue({ isPending: false, data: SPECIALIST })
    hooks.useQualityTickets.mockReturnValue(page([makeTicket()], 1, 0))
    hooks.useQualityTicketDialogue.mockImplementation((_id: string, enabled: boolean) => ({
      data: enabled
        ? [
            { role: 'user', text: 'Каков срок согласования нестандартного SLA?' },
            { role: 'assistant', text: 'Уточните провайдера.' },
            { role: 'user', text: 'Внешнее облако' },
          ]
        : undefined,
      isFetching: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }))

    render(<QualityDeskScreen />)
    expect(screen.queryByText(/Открыть диалог/)).toBeNull()
    expect(screen.queryByText('Внешнее облако')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Показать весь диалог' }))
    expect(screen.getByText('Внешнее облако')).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: /вопрос/i })).toBeNull()
    expect(navigate).not.toHaveBeenCalled()
  })
})
