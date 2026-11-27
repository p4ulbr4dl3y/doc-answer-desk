import { Link } from '@tanstack/react-router'
import { useState } from 'react'

import { useQualityTicketDialogue, useResolveQualityTicket } from '@/api/qualityTickets'
import type { DocumentInfo, QualityTicket } from '@/api/types'
import { documentOption } from '@/lib/format'
import { formatWhen } from '@/lib/format'
import { regulationName, ticketNumberLabel, ticketStatusLabel } from '@/lib/quality'
import { BOUNDS } from '@/lib/wire'

import { Button, Card, ErrorNotice } from '@/components/ui'
import { Select } from '@/components/select'

/**
 * One ticket, read: what a person asked, why the assistant could not answer, what the
 * Service wrote back, and — for a specialist — the form that turns an answer into a ruling.
 *
 * The form sits on the card's own paper and not in a box of its own: it is the card's last
 * section, under a hairline, and every field is the product's field (`field`, `Select`).
 * Publication is the one write on this screen, so it is the one filled button; cancelling
 * is not offered because there is nothing to cancel — the draft is the form.
 */
export function QualityTicketInspector({
  ticket,
  documents,
  canResolve,
}: {
  ticket: QualityTicket
  documents: readonly DocumentInfo[]
  canResolve: boolean
}) {
  const resolve = useResolveQualityTicket()
  const [answer, setAnswer] = useState(ticket.specialist_answer || '')
  const [regulationId, setRegulationId] = useState(ticket.regulation_document_id || '')
  const [section, setSection] = useState(ticket.section_ref || '')
  const [letterOpen, setLetterOpen] = useState(false)
  const [dialogueOpen, setDialogueOpen] = useState(false)
  const wholeDialogue = useQualityTicketDialogue(ticket.id, dialogueOpen)

  const resolved = ticket.status === 'resolved'
  const chosen = documents.find((doc) => doc.document_id === regulationId)
  const options = documents.map((doc) => {
    // One name per document, the same one the corpus and the picker print: a file name
    // beside it is the second half of the row, and a select option has one line.
    const row = documentOption(doc)
    return { value: row.id, label: row.name }
  })
  const trimmed = answer.trim()

  async function publish() {
    if (!trimmed || resolve.isPending) return
    await resolve.mutateAsync({
      ticketId: ticket.id,
      body: {
        specialist_answer: trimmed,
        regulation_document_id: regulationId,
        regulation_title: chosen ? documentOption(chosen).name : '',
        section_ref: section.trim(),
      },
    })
  }

  return (
    <Card
      // The number is the ticket's name — the letter to the Service carries the same one —
      // and it is data, so it is set in mono on the header's own line. The status is a
      // sentence under it rather than a chip: two rows in this queue differ by a fact of the
      // process, and a colour is the worst way to say which.
      title={
        <span className="numeric font-mono text-body">{ticketNumberLabel(ticket.number)}</span>
      }
      subtitle={`${formatWhen(ticket.created_at)} · ${ticketStatusLabel(ticket.status)}`}
    >
      <div className="divide-y divide-rule">
        <section className="px-4 py-3">
          <p className="rule-label">Вопрос сотрудника</p>
          <p className="mt-1 whitespace-pre-wrap font-serif text-read text-ink">
            {ticket.question}
          </p>
        </section>

        {ticket.dialogue.length > 0 || ticket.session_id ? (
          <section className="px-4 py-3">
            <p className="rule-label">Как шёл разговор</p>
            {/* Read here, not in the employee's chat: that screen has a composer, and the
                desk must not be able to ask in another person's name. */}
            <ol className="mt-1.5 space-y-1.5">
              {(wholeDialogue.data && dialogueOpen ? wholeDialogue.data : ticket.dialogue).map(
                (turn, index) => (
                  <li key={index} className="text-small leading-5 text-ink">
                    <span className="font-mono text-caption text-ink-faint">
                      {turn.role === 'user' ? 'Сотрудник · ' : 'Ассистент · '}
                    </span>
                    <span className="whitespace-pre-wrap">{turn.text}</span>
                  </li>
                ),
              )}
            </ol>
            {ticket.session_id ? (
              <Button
                variant="ghost"
                size="sm"
                className="-ml-2.5 mt-1"
                aria-expanded={dialogueOpen}
                disabled={dialogueOpen && wholeDialogue.isFetching}
                onClick={() => setDialogueOpen((open) => !open)}
              >
                {dialogueOpen
                  ? wholeDialogue.isFetching
                    ? 'Загружаю диалог…'
                    : 'Показать только последние реплики'
                  : 'Показать весь диалог'}
              </Button>
            ) : null}
            {dialogueOpen && wholeDialogue.isError ? (
              <ErrorNotice
                error={wholeDialogue.error}
                title="Диалог не загрузился"
                onRetry={() => void wholeDialogue.refetch()}
              />
            ) : null}
          </section>
        ) : null}

        {ticket.assistant_note ? (
          <section className="px-4 py-3">
            <p className="rule-label">Почему не ответил</p>
            <p className="mt-1 whitespace-pre-wrap text-small leading-5 text-ink-soft">
              {ticket.assistant_note}
            </p>
          </section>
        ) : null}

        <section className="px-4 py-3">
          <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
            <p className="rule-label">Письмо в Службу качества</p>
            <span className="font-mono text-caption break-words text-ink-faint">
              {ticket.email_to} · {ticket.email_delivery === 'smtp' ? 'SMTP' : 'исходящие'}
            </span>
          </div>
          <Button
            variant="ghost"
            size="sm"
            className="-ml-2.5 mt-1"
            aria-expanded={letterOpen}
            onClick={() => setLetterOpen((open) => !open)}
          >
            {letterOpen ? 'Скрыть письмо' : 'Показать письмо'}
          </Button>
          {letterOpen ? (
            <pre className="mt-1 max-h-80 overflow-y-auto whitespace-pre-wrap border border-rule bg-paper p-3 font-mono text-caption leading-5 text-ink-soft">
              {ticket.email_body}
            </pre>
          ) : null}
        </section>

        {resolved ? (
          <section className="px-4 py-3">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
              <p className="rule-label">Разъяснение в базе знаний</p>
              {ticket.resolved_at ? (
                <span className="numeric font-mono text-caption text-ink-faint">
                  {formatWhen(ticket.resolved_at)}
                </span>
              ) : null}
            </div>
            <p className="mt-1 whitespace-pre-wrap font-serif text-read text-ink">
              {ticket.specialist_answer}
            </p>
            {ticket.regulation_title ? (
              <p className="mt-1 font-mono text-caption text-ink-faint">
                {regulationName(ticket.regulation_title)}
                {ticket.section_ref ? ` · ${ticket.section_ref}` : ''}
              </p>
            ) : null}
            {ticket.ruling_document_id ? (
              <Link
                to="/corpus/$documentId"
                params={{ documentId: ticket.ruling_document_id }}
                className="mt-2 inline-block text-small font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 can-hover:decoration-ink"
              >
                Открыть разъяснение в корпусе
              </Link>
            ) : null}
          </section>
        ) : canResolve ? (
          <section className="px-4 py-3">
            <p className="rule-label">Ответ специалиста</p>
            {/* Two facts, in the order a person decides them: what the ruling is attached
                to, then the ruling itself. The section is a line of the regulation, not a
                second title — it is data, so it is mono when it is printed. */}
            <div className="mt-2 grid gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="block text-caption text-ink-soft">Регламент</span>
                <Select
                  value={regulationId}
                  options={options}
                  onChange={setRegulationId}
                  label="Регламент, к которому привязано разъяснение"
                  placeholder="Без привязки"
                />
              </label>
              <label className="space-y-1">
                <span className="block text-caption text-ink-soft">Раздел или пункт</span>
                <input
                  value={section}
                  onChange={(event) => setSection(event.target.value)}
                  maxLength={BOUNDS.maxSectionRefChars}
                  placeholder="Раздел 7, п. 7.4"
                  className="field"
                />
              </label>
            </div>

            <label className="mt-3 block space-y-1">
              <span className="block text-caption text-ink-soft">Разъяснение</span>
              <textarea
                rows={5}
                required
                value={answer}
                onChange={(event) => setAnswer(event.target.value)}
                maxLength={BOUNDS.maxSpecialistAnswerChars}
                placeholder="Правило, по которому нужно отвечать. После публикации ассистент будет ссылаться на этот документ."
                className="field field-sizing-content max-h-72 min-h-14 resize-y py-2"
              />
            </label>

            {resolve.isError ? (
              <ErrorNotice error={resolve.error} title="Разъяснение не опубликовано" />
            ) : null}

            <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2">
              <Button onClick={() => void publish()} disabled={!trimmed || resolve.isPending}>
                {resolve.isPending ? 'Публикую…' : 'Опубликовать в базе знаний'}
              </Button>
              <span className="text-caption text-ink-faint">
                Появится в корпусе отдельным документом и станет источником для ответов.
              </span>
            </div>
          </section>
        ) : (
          <section className="px-4 py-3">
            <p className="text-caption text-ink-soft">
              Опубликовать разъяснение может специалист с правом загрузки документов.
            </p>
          </section>
        )}
      </div>
    </Card>
  )
}
