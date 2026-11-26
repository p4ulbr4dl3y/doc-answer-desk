import { useNavigate } from '@tanstack/react-router'
import { useRef, useState } from 'react'

import { can, useDocuments, useMe } from '@/api/queries'
import { useQualityTickets } from '@/api/qualityTickets'
import type { QualityTicket, TicketStatus } from '@/api/types'
import { EmptyState, ErrorNotice, PageHeader, Skeleton } from '@/components/ui'
import { chipClass } from '@/lib/chip'
import { formatWhen } from '@/lib/format'
import { isRuling, regulationName, ticketNumberLabel, ticketStatusLabel } from '@/lib/quality'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import { usePageTitle } from '@/hooks/usePageTitle'

import { QualityTicketInspector } from './quality/QualityTicketInspector'
import { SftExport } from './quality/SftExport'

/** The three views of one queue: everything, what waits for a person, what is published. */
const FILTERS: readonly { value: 'all' | TicketStatus; label: string }[] = [
  { value: 'all', label: 'Все' },
  { value: 'open', label: 'Ожидают' },
  { value: 'resolved', label: 'В базе знаний' },
]

/**
 * The desk: the questions the corpus could not answer, and what a specialist did with them.
 *
 * The screen answers one question — «что сейчас ждёт человека?» — so the queue is the page
 * and the chosen ticket is read beside it. The column is the same work-screen width as the
 * queue and the access list (ADR-0049): a list of tickets is scanned, not measured.
 *
 * The published ruling is the point of the whole loop, so the filter that shows it is a
 * word in a row of chips, not a filled black button beside two others: three primary
 * buttons in a header is three actions worth doing at once, and two of them only narrow.
 */
export function QualityDeskScreen() {
  usePageTitle('Служба качества')
  const navigate = useNavigate()
  const me = useMe()
  const canRead = can(me.data, 'feedback:read')
  const canResolve = canRead && can(me.data, 'ingest')
  const [filter, setFilter] = useState<'all' | TicketStatus>('open')
  const [selectedId, setSelectedId] = useState<string | null>(null)

  const tickets = useQualityTickets(canRead, filter === 'all' ? undefined : filter)
  // The regulations a ruling may be attached to. Read under `feedback:read`, not under the
  // right to publish: a specialist who may read the queue and may not write still has to
  // recognise the regulation a resolved ticket names. The list arrives in the query cache
  // the chat already filled, so naming a document costs the desk no request of its own.
  const corpus = useDocuments(undefined, 200, canRead)

  if (me.isPending) return <Skeleton rows={4} />
  if (!canRead) {
    return (
      <EmptyState title="Раздел недоступен" titleAs="h1">
        Очередь обращений видят специалисты с правом просмотра отзывов и обращений. Право выдаётся
        отдельным ключом.
      </EmptyState>
    )
  }

  const items = tickets.data?.items ?? []
  const openCount = tickets.data?.open_count ?? 0
  const resolvedCount = tickets.data?.resolved_count ?? 0
  const counts: Record<'all' | TicketStatus, number> = {
    all: openCount + resolvedCount,
    open: openCount,
    resolved: resolvedCount,
  }
  const active = items.find((item) => item.id === selectedId) ?? items[0] ?? null
  const regulations = (corpus.data?.documents ?? []).filter((doc) => !isRuling(doc))

  return (
    // The desk is a work screen, so it takes the queue's column (ADR-0049) — and, once the
    // window has the room, the same measure-plus-rail shape the dialogue uses: the queue
    // stands in the margin nothing else needs, and the ticket that is open gets the reading
    // column to itself. Two bordered panels of equal weight made the open ticket look like
    // a second list.
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-5">
      <PageHeader
        title="Служба качества"
        description="Вопросы, на которые в действующих регламентах нет ответа. Опубликованное разъяснение привязывается к регламенту и сразу становится источником для ассистента."
        actions={resolvedCount > 0 ? <SftExport /> : undefined}
      />

      {/* Three chips, and the pressed one is the view on screen. The counts are the
          server's, not the length of a page: a filter that says «Ожидают 1» over a list of
          fifty is the one number a specialist decides with. */}
      <div role="group" aria-label="Фильтр очереди" className="flex flex-wrap items-center gap-1.5">
        {FILTERS.map((entry) => (
          <button
            key={entry.value}
            type="button"
            aria-pressed={filter === entry.value}
            onClick={() => {
              setFilter(entry.value)
              setSelectedId(null)
            }}
            className={chipClass(filter === entry.value)}
          >
            {entry.label}
            <span className="numeric ml-1.5">{counts[entry.value]}</span>
          </button>
        ))}
      </div>

      {tickets.isError ? (
        <ErrorNotice
          error={tickets.error}
          title="Очередь не загрузилась"
          onRetry={() => void tickets.refetch()}
        />
      ) : tickets.isPending ? (
        <Skeleton rows={4} />
      ) : items.length === 0 ? (
        <EmptyState
          align="start"
          title={
            filter === 'resolved'
              ? 'Разъяснений пока нет'
              : filter === 'open'
                ? 'Ничего не ждёт ответа'
                : 'Обращений пока нет'
          }
        >
          {filter === 'all'
            ? 'Когда ассистент не найдёт ответа в действующих регламентах, обращение появится здесь с контекстом диалога и черновиком письма.'
            : filter === 'open'
              ? 'Все обращения разобраны. Новое появится здесь, как только ассистент передаст вопрос в Службу качества.'
              : 'Опубликованное разъяснение появится здесь и сразу станет доступно ассистенту.'}
        </EmptyState>
      ) : (
        <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,var(--container-measure))_20rem] lg:justify-center lg:gap-10 xl:gap-14">
          {/* The queue is the rail: a list is scanned, so it stands in the margin at a
              width of its own, and the ticket is read in the measure next to it. On a phone
              the two stack in the order a person works — what waits, then the one they
              picked. */}
          <div className="min-w-0 lg:order-2 lg:col-start-2 lg:row-start-1 lg:sticky lg:top-20">
            <QueueColumn items={items} activeId={active?.id ?? null} onOpen={setSelectedId} />
          </div>

          <div className="min-w-0 lg:order-1 lg:col-start-1 lg:row-start-1">
            {active ? (
              <QualityTicketInspector
                key={`${active.id}:${active.status}`}
                ticket={active}
                documents={regulations}
                canResolve={canResolve}
                onOpenDialogue={(sessionId) =>
                  void navigate({
                    to: '/chat/$sessionId',
                    params: { sessionId },
                  })
                }
              />
            ) : null}
          </div>
        </div>
      )}
    </div>
  )
}

/**
 * The queue, closed in its own box: a heading that counts what is in it, the rows, and a
 * shade over the bottom edge when the list is longer than the box.
 *
 * The column scrolls inside itself on a wide screen so the ticket beside it can be as tall
 * as its own text; a page that scrolled to the end of fifty rows took the open ticket off
 * the top of the window with it.
 */
function QueueColumn({
  items,
  activeId,
  onOpen,
}: {
  items: readonly QualityTicket[]
  activeId: string | null
  onOpen: (id: string) => void
}) {
  const listRef = useRef<HTMLOListElement>(null)
  const more = useMoreBelow(listRef, items.length)

  return (
    <nav aria-label="Очередь обращений" className="min-w-0">
      <p className="rule-label border-b border-rule pb-1.5">
        Очередь<span className="numeric ml-1.5 font-mono">{items.length}</span>
      </p>
      <ol
        ref={listRef}
        className={`divide-y divide-rule lg:max-h-[calc(100dvh-9rem)] lg:overflow-y-auto lg:overscroll-contain ${
          more ? 'scroll-shade' : ''
        }`}
      >
        {items.map((item) => (
          <li key={item.id}>
            <TicketRow ticket={item} active={activeId === item.id} onOpen={() => onOpen(item.id)} />
          </li>
        ))}
      </ol>
    </nav>
  )
}

/**
 * One ticket, closed: when it arrived, what it is about, and where it stands.
 *
 * The number is the row's name because the letter that carries it to the Service carries
 * the same number; the topic is the reader's question in the queue's own words. A resolved
 * row says so in its own line rather than in a green chip: the colour would be the only
 * thing distinguishing two rows that differ by a fact of the process.
 */
function TicketRow({
  ticket,
  active,
  onOpen,
}: {
  ticket: QualityTicket
  active: boolean
  onOpen: () => void
}) {
  const resolved = ticket.status === 'resolved'
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-current={active ? 'true' : undefined}
      className={`flex min-h-11 w-full flex-col gap-1 px-3 py-2.5 text-left transition-colors duration-150 ease-out-quick focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ink ${
        active ? 'bg-marker-soft/60' : 'can-hover:bg-rule/40'
      }`}
    >
      <span className="flex w-full items-baseline justify-between gap-2">
        <span className={`numeric font-mono text-caption ${active ? 'text-ink' : 'text-ink-soft'}`}>
          {ticketNumberLabel(ticket.number)}
        </span>
        <span className="numeric shrink-0 font-mono text-caption text-ink-faint">
          {formatWhen(ticket.created_at)}
        </span>
      </span>
      <span
        className={`line-clamp-2 text-small ${active ? 'font-medium text-ink' : 'text-ink'}`}
        title={ticket.question}
      >
        {ticket.question}
      </span>
      {/* One caption per row, not two: a resolved ticket says what it became, and an open
          one says what it is about — the badge only repeats a word the row already spoke,
          and two lines of furniture per queue row is how a list becomes a table. */}
      {resolved ? (
        <span className="font-mono text-caption text-ink-faint">
          {ticketStatusLabel('resolved')}
          {ticket.regulation_title ? ` · ${regulationName(ticket.regulation_title)}` : ''}
        </span>
      ) : null}
    </button>
  )
}
