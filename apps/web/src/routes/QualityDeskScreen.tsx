import { useState } from 'react'

import { qualitySftExportUrl, useQualityTickets } from '@/api/qualityTickets'
import { can, useDocuments, useMe } from '@/api/queries'
import type { TicketStatus } from '@/api/types'
import { Badge, Button, Card, EmptyState, ErrorNotice, PageHeader, Skeleton } from '@/components/ui'
import { usePageTitle } from '@/hooks/usePageTitle'
import { formatWhen } from '@/lib/format'

import { QualityTicketInspector } from './quality/QualityTicketInspector'

export function QualityDeskScreen() {
  usePageTitle('Служба качества')
  const me = useMe()
  const canRead = can(me.data, 'feedback:read')
  const canResolve = canRead && can(me.data, 'ingest')
  const [filter, setFilter] = useState<'all' | TicketStatus>('all')
  const [selectedId, setSelectedId] = useState<string | null>(null)

  const ticketsQuery = useQualityTickets(canRead, filter === 'all' ? undefined : filter)
  const corpusQuery = useDocuments(undefined, 200, canResolve)

  if (!canRead) {
    return (
      <EmptyState title="Доступ ограничен" titleAs="h1">
        Раздел «Служба качества» доступен специалистам с правом просмотра обращений.
      </EmptyState>
    )
  }

  const items = ticketsQuery.data?.items ?? []
  const openCount = ticketsQuery.data?.open_count ?? 0
  const resolvedCount = ticketsQuery.data?.resolved_count ?? 0
  const activeTicket = items.find((item) => item.id === selectedId) ?? items[0] ?? null
  const regulations = (corpusQuery.data?.documents ?? []).filter(
    (doc) => doc.attrs?.kind !== 'quality_ruling',
  )

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Контур пополнения базы знаний"
        title="Служба качества"
        description="Обращения сотрудников по вопросам вне действующих регламентов. Опубликованный ответ привязывается к нормативному документу и сразу становится доступен ИИ-ассистенту."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant={filter === 'all' ? 'primary' : 'secondary'}
              onClick={() => setFilter('all')}
            >
              Все ({openCount + resolvedCount})
            </Button>
            <Button
              size="sm"
              variant={filter === 'open' ? 'primary' : 'secondary'}
              onClick={() => setFilter('open')}
            >
              Ожидают ({openCount})
            </Button>
            <Button
              size="sm"
              variant={filter === 'resolved' ? 'primary' : 'secondary'}
              onClick={() => setFilter('resolved')}
            >
              В базе знаний ({resolvedCount})
            </Button>
            {resolvedCount > 0 ? (
              <a
                href={qualitySftExportUrl()}
                download="quality-service-sft.jsonl"
                className="inline-flex h-8 items-center rounded-control border border-rule-strong bg-sheet px-3 font-mono text-caption font-medium text-ink transition-colors can-hover:border-ink can-hover:bg-marker-soft"
              >
                Скачать SFT JSONL
              </a>
            ) : null}
          </div>
        }
      />

      {ticketsQuery.isError ? (
        <ErrorNotice
          error={ticketsQuery.error}
          title="Не удалось загрузить очередь обращений"
          onRetry={() => void ticketsQuery.refetch()}
        />
      ) : ticketsQuery.isPending ? (
        <Skeleton rows={4} />
      ) : items.length === 0 ? (
        <EmptyState title="Очередь обращений пуста">
          Когда ИИ-консультант столкнётся с вопросом, на который нет ответа в действующих
          регламентах, здесь автоматически появится запрос №СК-… с контекстом диалога и превью
          письма.
        </EmptyState>
      ) : (
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(18rem,23rem)_1fr]">
          <Card title="Очередь запросов" subtitle={`Показано: ${items.length}`}>
            <ul className="divide-y divide-rule">
              {items.map((item) => {
                const isSelected = activeTicket?.id === item.id
                return (
                  <li key={item.id}>
                    <button
                      type="button"
                      aria-current={isSelected ? 'true' : undefined}
                      onClick={() => setSelectedId(item.id)}
                      className={`flex w-full flex-col gap-1.5 px-4 py-3 text-left transition-colors duration-150 ease-out-quick can-hover:bg-marker-soft ${
                        isSelected ? 'bg-marker-soft font-medium' : ''
                      }`}
                    >
                      <div className="flex w-full items-center justify-between gap-2">
                        <Badge tone={item.status === 'resolved' ? 'green' : 'blue'}>
                          №{item.number}
                        </Badge>
                        <span className="numeric font-mono text-caption text-ink-faint">
                          {formatWhen(item.created_at)}
                        </span>
                      </div>
                      <span title={item.topic} className="line-clamp-2 text-small text-ink">
                        {item.topic}
                      </span>
                      <span
                        title={item.question}
                        className="line-clamp-1 text-caption text-ink-soft"
                      >
                        {item.question}
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          </Card>

          {activeTicket ? (
            <QualityTicketInspector
              key={`${activeTicket.id}:${activeTicket.status}`}
              ticket={activeTicket}
              documents={regulations}
              canResolve={canResolve}
            />
          ) : null}
        </div>
      )}
    </div>
  )
}
