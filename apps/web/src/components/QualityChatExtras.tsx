import { Link } from '@tanstack/react-router'
import { useState } from 'react'

import { can, useMe } from '@/api/queries'
import { useQualityTicket, useQualityTickets } from '@/api/qualityTickets'
import type { QualityTicket } from '@/api/types'
import { Icon } from '@/components/icons'
import { chipClass } from '@/lib/chip'
import { regulationName, ticketNumberLabel, ticketStatusLabel } from '@/lib/quality'

import { Button } from './ui'

/** The one shape of the desk's address, so the two links to it cannot disagree. */
const DESK_LINK =
  'text-small font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 can-hover:decoration-ink'

/**
 * The choices a clarifying turn offers.
 *
 * A chip, not a control with a box of its own: the answer already asked the question, and
 * these are the words the reader could have said. Choosing one asks it as the next turn —
 * `onSelectOption` is the composer's own `ask` — so nothing new is sent that the reader
 * could not have typed. The list is bounded by the server (`2–4` options), and it is
 * printed only on a turn that is still the last one: an old turn's buttons would ask its
 * question again from the middle of a dialogue.
 */
export function ClarifyOptionsBar({
  options,
  onSelectOption,
}: {
  options: readonly string[]
  onSelectOption?: (option: string) => void
}) {
  if (options.length === 0 || !onSelectOption) return null
  return (
    <div className="mt-4">
      <p className="rule-label">Уточните</p>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {options.map((option) => (
          <button
            key={option}
            type="button"
            onClick={() => onSelectOption(option)}
            className={chipClass(false)}
          >
            {option}
          </button>
        ))}
      </div>
    </div>
  )
}

/**
 * Where the question went: the ticket the answerer opened, and the letter the Service
 * received.
 *
 * A line of the dialogue, not a card in it. The block belongs under the answer it explains,
 * so its frame is a hairline on the left and its title is the block's only heading —
 * a bordered panel with a header would be a second screen inside an answer. The one fact
 * the reader needs is the address, so the number is printed once, in mono, and everything
 * else is a sentence: nobody reads an email subject to learn that a ticket exists.
 *
 * The letter is a disclosure, not a second document. Its body is the Service's business and
 * a reader's own words; the desk keeps it open, and this screen folds it away.
 */
export function EscalationBlock({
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
  // One read of the ticket itself, under the initiator's own right (`ask`): a reader who
  // escalated a question must be able to see the Service's answer without a specialist key.
  // It is also what tells the block that a ruling was published, because a reader never has
  // `feedback:read` and so never sees the desk's queue at all.
  const ticket = useQualityTicket(ticketId, Boolean(ticketId))
  // The desk's list is on screen only for a specialist; where it is, it is already loaded
  // and the ticket above is answered from memory.
  const desk = useQualityTickets(false)
  // The desk is a specialist's screen (`feedback:read`). The person who asked has the right
  // to see their own ticket — the read above proves it — but not to walk into the queue, so
  // the link is offered only where the queue would open.
  const me = useMe()
  const canOpenDesk = can(me.data, 'feedback:read')
  const detail = ticket.data ?? desk.data?.items.find((item) => item.id === ticketId) ?? null
  const [open, setOpen] = useState(false)
  const resolved = detail?.status === 'resolved'
  const emailTo = detail?.email_to || ticketEmailTo
  const emailSubject = detail?.email_subject || ticketEmailSubject
  const letter = detail?.email_body ?? ''

  return (
    <section
      aria-label={`Обращение ${ticketNumberLabel(ticketNumber)}`}
      className="mt-4 border-l-2 border-rule-strong pl-3"
    >
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className="numeric font-mono text-small font-medium text-ink">
          {ticketNumberLabel(ticketNumber)}
        </span>
        {detail ? (
          <span className="font-mono text-caption text-ink-faint">
            {ticketStatusLabel(detail.status)}
          </span>
        ) : null}
      </div>

      <p className="mt-1 text-small leading-5 text-ink-soft">
        {/* The refusal above already said that the corpus has no answer; this line is about
            the ticket, so it says what happens next and does not repeat the verdict. */}
        {resolved
          ? 'Служба качества опубликовала разъяснение: оно уже в базе знаний, и ассистент отвечает по нему.'
          : 'Разъяснение появится в базе знаний, когда специалист его опубликует, — и ассистент начнёт отвечать по нему.'}
      </p>

      {resolved && detail?.specialist_answer ? (
        <div className="mt-2">
          <p className="rule-label">Разъяснение</p>
          <p className="mt-1 whitespace-pre-wrap font-serif text-read text-ink">
            {detail.specialist_answer}
          </p>
          {detail.regulation_title ? (
            <p className="mt-1 font-mono text-caption text-ink-faint">
              {regulationName(detail.regulation_title)}
              {detail.section_ref ? ` · ${detail.section_ref}` : ''}
            </p>
          ) : null}
          {detail.ruling_document_id ? (
            // A route link, not an anchor: the app is one document, and an anchor would
            // reload it — losing the dialogue the ruling is explaining.
            <Link
              to="/corpus/$documentId"
              params={{ documentId: detail.ruling_document_id }}
              className={`${DESK_LINK} mt-1 inline-block`}
            >
              Открыть разъяснение в корпусе
            </Link>
          ) : null}
        </div>
      ) : null}

      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
        {letter ? (
          <Button
            variant="ghost"
            size="sm"
            className="-ml-2.5"
            aria-expanded={open}
            onClick={() => setOpen((next) => !next)}
          >
            {open ? 'Скрыть письмо' : 'Письмо в Службу качества'}
            <Icon
              name="chevronDown"
              className={`size-3 transition-transform duration-150 ease-out-quick ${
                open ? 'rotate-180' : ''
              }`}
            />
          </Button>
        ) : null}
        {canOpenDesk ? (
          <Link to="/quality" className={DESK_LINK}>
            Очередь Службы качества
          </Link>
        ) : null}
      </div>

      {open ? (
        <div className="mt-2">
          {emailTo || emailSubject ? (
            <p className="mb-1.5 font-mono text-caption break-words text-ink-faint">
              {emailTo ? `Кому: ${emailTo}` : ''}
              {emailTo && emailSubject ? ' · ' : ''}
              {emailSubject ? `Тема: ${emailSubject}` : ''}
            </p>
          ) : null}
          <pre className="max-h-64 overflow-y-auto whitespace-pre-wrap border border-rule bg-paper p-3 font-mono text-caption leading-5 text-ink-soft">
            {letter}
          </pre>
        </div>
      ) : null}
    </section>
  )
}

/**
 * One published ruling, named and dated: the row a reader follows when the knowledge base
 * grew while they were reading.
 *
 * The status is the sentence, not a badge: a resolved ticket is the one state a reader
 * comes back for, and a chip that repeats the word already in the line is furniture.
 */
export function RulingLine({ ticket }: { ticket: QualityTicket }) {
  const answer = ticket.specialist_answer.trim()
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <span className="truncate text-small text-ink" title={ticket.topic || ticket.question}>
        {ticket.topic || ticket.question}
      </span>
      {answer ? (
        <span className="line-clamp-2 text-caption leading-5 text-ink-soft" title={answer}>
          {answer}
        </span>
      ) : null}
      <span className="numeric font-mono text-caption text-ink-faint">
        {ticketNumberLabel(ticket.number)}
        {ticket.regulation_title ? ` · ${regulationName(ticket.regulation_title)}` : ''}
      </span>
    </div>
  )
}
