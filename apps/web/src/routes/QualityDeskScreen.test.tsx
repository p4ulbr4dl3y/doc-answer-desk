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
}))

vi.mock('@/api/queries', () => ({
  can: (me: MeResponse | undefined, scope: string) =>
    Boolean(me?.scopes.some((value) => value === '*' || value === scope)),
  useMe: hooks.useMe,
  useDocuments: hooks.useDocuments,
}))

vi.mock('@/api/qualityTickets', () => ({
  qualitySftExportUrl: () => '/v1/quality-tickets/export-sft',
  useQualityTickets: hooks.useQualityTickets,
  useResolveQualityTicket: hooks.useResolveQualityTicket,
}))

vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children }: { to: string; children: React.ReactNode }) => (
    <a href={to}>{children}</a>
  ),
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

describe('QualityDeskScreen', () => {
  const mutateAsync = vi.fn()

  beforeEach(() => {
    vi.clearAllMocks()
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

  it('denies access when user lacks feedback:read scope', () => {
    hooks.useMe.mockReturnValue({ data: READER })
    hooks.useQualityTickets.mockReturnValue({ data: undefined, isPending: false })

    render(<QualityDeskScreen />)
    expect(screen.getByRole('heading', { name: 'Доступ ограничен' })).toBeInTheDocument()
  })

  it('allows specialist to link a regulation and publish an answer into the KB', async () => {
    const user = userEvent.setup()
    hooks.useMe.mockReturnValue({ data: SPECIALIST })
    hooks.useQualityTickets.mockReturnValue({
      isPending: false,
      isError: false,
      data: {
        items: [makeTicket()],
        open_count: 1,
        resolved_count: 1,
      },
    })
    mutateAsync.mockResolvedValueOnce({})

    render(<QualityDeskScreen />)

    expect(screen.getByRole('heading', { name: 'Служба качества' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Скачать SFT JSONL' })).toBeInTheDocument()

    await user.selectOptions(
      screen.getByLabelText('Привязать к регламенту в базе знаний'),
      'reg-tech',
    )
    await user.type(screen.getByPlaceholderText('Например: Раздел 7, п. 7.4'), 'Раздел 6, п. 6.8')
    await user.type(
      screen.getByPlaceholderText(/Введите точное правило по регламенту/),
      'Нестандартный SLA согласуется руководителем практики в течение 3 рабочих дней.',
    )

    await user.click(screen.getByRole('button', { name: 'Опубликовать ответ в базу знаний' }))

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
})
