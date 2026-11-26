import { Link } from '@tanstack/react-router'
import { useState } from 'react'

import { useResolveQualityTicket } from '@/api/qualityTickets'
import type { DocumentInfo, QualityTicket } from '@/api/types'
import { Badge, Button, Card, ErrorNotice } from '@/components/ui'
import { formatWhen } from '@/lib/format'

export function QualityTicketInspector({
  ticket,
  documents,
  canResolve,
}: {
  ticket: QualityTicket
  documents: readonly DocumentInfo[]
  canResolve: boolean
}) {
  const resolveMutation = useResolveQualityTicket()
  const [answer, setAnswer] = useState(ticket.specialist_answer || '')
  const [regDocId, setRegDocId] = useState(ticket.regulation_document_id || '')
  const [sectionRef, setSectionRef] = useState(ticket.section_ref || '')
  const [showEmail, setShowEmail] = useState(false)

  const selectedDoc = documents.find((doc) => doc.document_id === regDocId)
  const resolved = ticket.status === 'resolved'

  async function submitResolution() {
    const trimmed = answer.trim()
    if (!trimmed || resolveMutation.isPending) return
    await resolveMutation.mutateAsync({
      ticketId: ticket.id,
      body: {
        specialist_answer: trimmed,
        regulation_document_id: regDocId,
        regulation_title:
          selectedDoc?.display_name || selectedDoc?.title || selectedDoc?.source_name || '',
        section_ref: sectionRef.trim(),
      },
    })
  }

  return (
    <Card
      title={`Обращение №${ticket.number} — ${ticket.topic}`}
      subtitle={`${formatWhen(ticket.created_at)} · Инициатор: ${ticket.created_by}`}
      actions={
        <Badge tone={resolved ? 'green' : 'blue'}>
          {resolved ? 'Опубликовано в БЗ' : 'Ожидает ответа'}
        </Badge>
      }
    >
      <div className="space-y-4 p-4">
        <div className="space-y-1.5">
          <p className="rule-label">Вопрос сотрудника</p>
          <p className="whitespace-pre-wrap font-serif text-read font-medium text-ink">
            {ticket.question}
          </p>
          {ticket.session_id ? (
            <Link
              to="/chat/$sessionId"
              params={{ sessionId: ticket.session_id }}
              className="inline-block text-caption font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 can-hover:decoration-ink"
            >
              Открыть исходный диалог ›
            </Link>
          ) : null}
        </div>

        {ticket.dialogue && ticket.dialogue.length > 0 ? (
          <div className="space-y-1.5 border-t border-rule pt-3">
            <p className="rule-label">Контекст диалога</p>
            <ul className="space-y-1.5 rounded-control border border-rule bg-paper p-3">
              {ticket.dialogue.map((turn, idx) => (
                <li key={idx} className="text-small leading-5 text-ink">
                  <span className="font-mono text-caption text-ink-faint">
                    {turn.role === 'user' ? 'Сотрудник: ' : 'ИИ-консультант: '}
                  </span>
                  {turn.text}
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {ticket.assistant_note ? (
          <div className="space-y-1 border-t border-rule pt-3">
            <p className="rule-label">Заключение ИИ при эскалации</p>
            <p className="whitespace-pre-wrap text-small leading-5 text-ink-soft">
              {ticket.assistant_note}
            </p>
          </div>
        ) : null}

        <div className="border-t border-rule pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-mono text-caption text-ink-soft">
              Уведомление ({ticket.email_delivery === 'smtp' ? 'SMTP' : 'Outbox'}):{' '}
              {ticket.email_to}
            </p>
            <Button size="sm" variant="secondary" onClick={() => setShowEmail((v) => !v)}>
              {showEmail ? 'Скрыть письмо' : 'Показать письмо'}
            </Button>
          </div>
          {showEmail ? (
            <pre className="mt-2 whitespace-pre-wrap rounded-control border border-rule bg-paper p-3 font-mono text-caption leading-5 text-ink">
              {ticket.email_body}
            </pre>
          ) : null}
        </div>

        {resolved ? (
          <div className="space-y-2 rounded-panel border border-jade/25 bg-jade-soft p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="rule-label">Опубликованное разъяснение в базе знаний</p>
              {ticket.resolved_at ? (
                <span className="font-mono text-caption text-ink-soft">
                  {formatWhen(ticket.resolved_at)}
                </span>
              ) : null}
            </div>
            {ticket.regulation_title ? (
              <p className="font-mono text-caption text-ink-soft">
                Привязанный регламент: {ticket.regulation_title}
                {ticket.section_ref ? ` · ${ticket.section_ref}` : ''}
              </p>
            ) : null}
            <p className="whitespace-pre-wrap text-body leading-6 text-ink">
              {ticket.specialist_answer}
            </p>
            {ticket.ruling_document_id ? (
              <Link
                to="/corpus/$documentId"
                params={{ documentId: ticket.ruling_document_id }}
                search={{}}
                className="inline-block text-small font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 can-hover:decoration-ink"
              >
                Открыть документ разъяснения в корпусе ›
              </Link>
            ) : null}
          </div>
        ) : canResolve ? (
          <form
            className="space-y-3 border-t border-rule pt-4"
            onSubmit={(event) => {
              event.preventDefault()
              void submitResolution()
            }}
          >
            <p className="rule-label">Подготовка ответа и пополнение базы знаний</p>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="block text-caption text-ink-soft">
                  Привязать к регламенту в базе знаний
                </span>
                <select
                  aria-label="Привязать к регламенту в базе знаний"
                  value={regDocId}
                  onChange={(e) => setRegDocId(e.target.value)}
                  className="min-h-11 w-full rounded-control border border-rule-strong bg-sheet px-2.5 text-small text-ink"
                >
                  <option value="">— Общее разъяснение (без привязки) —</option>
                  {documents.map((doc) => (
                    <option key={doc.document_id} value={doc.document_id}>
                      {doc.display_name || doc.title || doc.source_name || doc.document_id}
                    </option>
                  ))}
                </select>
              </label>

              <label className="space-y-1">
                <span className="block text-caption text-ink-soft">Раздел / пункт регламента</span>
                <input
                  type="text"
                  value={sectionRef}
                  onChange={(e) => setSectionRef(e.target.value)}
                  placeholder="Например: Раздел 7, п. 7.4"
                  className="min-h-11 w-full rounded-control border border-rule-strong bg-sheet px-3 text-small text-ink placeholder:text-ink-faint"
                />
              </label>
            </div>

            <label className="block space-y-1">
              <span className="block text-caption text-ink-soft">
                Официальное разъяснение специалиста Службы качества
              </span>
              <textarea
                rows={5}
                required
                value={answer}
                onChange={(e) => setAnswer(e.target.value)}
                placeholder="Введите точное правило по регламенту. После публикации ответ сразу индексируется в поисковую базу знаний…"
                className="w-full rounded-control border border-rule-strong bg-sheet p-3 text-small leading-5 text-ink placeholder:text-ink-faint"
              />
            </label>

            {resolveMutation.isError ? (
              <ErrorNotice error={resolveMutation.error} title="Не удалось опубликовать ответ" />
            ) : null}

            <div className="flex flex-wrap items-center justify-between gap-3">
              <span className="text-caption text-ink-faint">
                Ответ сформирует нормативное разъяснение №{ticket.number} и обновит векторный и
                полнотекстовый индекс.
              </span>
              <Button type="submit" disabled={!answer.trim() || resolveMutation.isPending}>
                {resolveMutation.isPending
                  ? 'Индексирую в БЗ…'
                  : 'Опубликовать ответ в базу знаний'}
              </Button>
            </div>
          </form>
        ) : (
          <p className="border-t border-rule pt-3 text-caption text-ink-soft">
            Для публикации разъяснения в базу знаний требуется право записи в корпус (`ingest`).
          </p>
        )}
      </div>
    </Card>
  )
}
