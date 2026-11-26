import { useState } from 'react'

import { getQualityTicket } from '@/api/qualityTickets'
import type { QualityTicket } from '@/api/types'

import { Badge, Button, Spinner } from './ui'

export function ClarifyOptionsBar({
  options,
  onSelectOption,
}: {
  options: readonly string[]
  onSelectOption?: (option: string) => void
}) {
  if (options.length === 0 || !onSelectOption) return null
  return (
    <div className="mt-3 space-y-2 border-t border-rule/70 pt-3">
      <p className="rule-label">Выберите уточнение</p>
      <div className="flex flex-wrap gap-2">
        {options.map((option) => (
          <button
            key={option}
            type="button"
            onClick={() => onSelectOption(option)}
            className="min-h-9 rounded-control border border-rule-strong bg-sheet px-3 py-1.5 text-left text-small text-ink transition-colors duration-150 ease-out-quick can-hover:border-ink can-hover:bg-marker-soft"
          >
            {option}
          </button>
        ))}
      </div>
    </div>
  )
}

export function EscalationTicketCard({
  ticketId,
  ticketNumber,
  ticketEmailTo = '',
  ticketEmailSubject = '',
}: {
  ticketId?: string
  ticketNumber: string
  ticketEmailTo?: string
  ticketEmailSubject?: string
}) {
  const [open, setOpen] = useState(false)
  const [detail, setDetail] = useState<QualityTicket | null>(null)
  const [loading, setLoading] = useState(false)

  async function togglePreview() {
    const next = !open
    setOpen(next)
    if (next && !detail && ticketId && !loading) {
      setLoading(true)
      try {
        const fetched = await getQualityTicket(ticketId)
        setDetail(fetched)
      } catch {
        // Keep header summary visible if details cannot be fetched.
      } finally {
        setLoading(false)
      }
    }
  }

  const resolved = detail?.status === 'resolved'
  const emailTo = detail?.email_to || ticketEmailTo
  const emailSubject = detail?.email_subject || ticketEmailSubject

  return (
    <section
      aria-label={`Обращение №${ticketNumber} в Службу качества`}
      className="mt-3 rounded-panel border border-azure/20 bg-azure-soft px-3.5 py-3"
    >
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={resolved ? 'green' : 'blue'}>№{ticketNumber}</Badge>
        <span className="text-small font-medium text-ink">
          {resolved
            ? 'Служба качества опубликовала разъяснение в базу знаний'
            : 'Запрос автоматически передан в Службу качества'}
        </span>
        <a
          href="/quality"
          className="ml-auto text-caption font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 can-hover:decoration-ink"
        >
          Панель Службы качества ›
        </a>
      </div>

      {emailTo || emailSubject ? (
        <p className="mt-1.5 font-mono text-caption text-ink-soft">
          {emailTo ? `Кому: ${emailTo}` : ''}
          {emailTo && emailSubject ? ' · ' : ''}
          {emailSubject ? `Тема: ${emailSubject}` : ''}
        </p>
      ) : null}

      {resolved && detail?.specialist_answer ? (
        <div className="mt-2.5 rounded-control border border-jade/25 bg-sheet px-3 py-2">
          <p className="rule-label">Официальный ответ Службы качества</p>
          {detail.regulation_title ? (
            <p className="mt-1 font-mono text-caption text-ink-soft">
              Регламент: {detail.regulation_title}
              {detail.section_ref ? ` · ${detail.section_ref}` : ''}
            </p>
          ) : null}
          <p className="mt-1 whitespace-pre-wrap text-small leading-5 text-ink">
            {detail.specialist_answer}
          </p>
        </div>
      ) : null}

      {ticketId ? (
        <div className="mt-2.5">
          <Button size="sm" variant="secondary" onClick={() => void togglePreview()}>
            {open ? 'Скрыть текст письма' : 'Показать отправленное письмо'}
          </Button>
        </div>
      ) : null}

      {open ? (
        <div className="mt-2.5 rounded-control border border-rule bg-sheet px-3 py-2.5">
          {loading ? (
            <Spinner label="Загружаю письмо…" />
          ) : detail?.email_body ? (
            <pre className="whitespace-pre-wrap font-mono text-caption leading-5 text-ink">
              {detail.email_body}
            </pre>
          ) : (
            <p className="text-caption text-ink-soft">
              Уведомление сформировано для {emailTo || 'Службы качества'}.
            </p>
          )}
        </div>
      ) : null}
    </section>
  )
}
