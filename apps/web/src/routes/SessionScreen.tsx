import { Link, useParams } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'

import {
  can,
  documentTitles,
  documentsOf,
  useAsk,
  useCorpusIndex,
  useMe,
  useSession,
} from '@/api/queries'
import type { Citation } from '@/api/types'
import { ChatMessages } from '@/components/Chat'
import { CitationDialog } from '@/components/CitationDialog'
import { Composer } from '@/components/Composer'
import { Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { isCancelled } from '@/lib/errors'
import { formatDate } from '@/lib/format'

export function SessionScreen() {
  const { sessionId } = useParams({ from: '/chat/$sessionId' })
  const me = useMe()
  const ask = useAsk()
  const detail = useSession(sessionId)
  const corpus = useCorpusIndex()
  const [text, setText] = useState('')
  const [selected, setSelected] = useState<{ sessionId: string; citation: Citation } | null>(null)
  const endRef = useRef<HTMLDivElement | null>(null)

  const pages = detail.data?.pages
  const messages = useMemo(
    () => (pages ? [...pages].reverse().flatMap((page) => page.messages) : []),
    [pages],
  )
  const session = pages?.[0]?.session
  const lastSeq = messages.at(-1)?.seq

  const titles = useMemo(() => documentTitles(documentsOf(corpus.data)), [corpus.data])

  const active = selected?.sessionId === sessionId ? selected.citation : null
  const allowed = can(me.data, 'ask')

  // Follow new answers. Loading older pages does not change the last seq, so the reader
  // stays where they were instead of being thrown to the bottom.
  useEffect(() => {
    endRef.current?.scrollIntoView({ block: 'nearest' })
  }, [lastSeq])

  async function submit() {
    const query = text.trim()
    if (!query || ask.isPending || !allowed) return
    try {
      await ask.mutateAsync({ query, session: sessionId })
      setText('')
    } catch {
      // Rendered below; the draft stays so the question can be resent.
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
      <div className="flex min-h-[70dvh] min-w-0 flex-col gap-5">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-lg font-semibold">{session?.title ?? 'Диалог'}</h1>
            {session ? (
              <p className="mt-1 text-xs text-neutral-500">{formatDate(session.started_at)}</p>
            ) : null}
          </div>
          <Link to="/" className="shrink-0">
            <Button variant="secondary" size="sm">
              Новый диалог
            </Button>
          </Link>
        </header>

        {detail.isPending ? <Spinner label="Загружаю диалог…" /> : null}

        {detail.isError ? (
          <ErrorNotice
            error={detail.error}
            title="Диалог не загрузился"
            onRetry={() => void detail.refetch()}
          />
        ) : null}

        {detail.data ? (
          <>
            {detail.hasNextPage ? (
              <div>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void detail.fetchNextPage()}
                  disabled={detail.isFetchingNextPage}
                >
                  {detail.isFetchingNextPage ? 'Загружаю…' : 'Более ранние сообщения'}
                </Button>
              </div>
            ) : null}
            <ChatMessages
              messages={messages}
              titles={titles}
              onSelect={(citation) => setSelected({ sessionId, citation })}
            />
          </>
        ) : null}

        {ask.isError && !isCancelled(ask.error) ? (
          <ErrorNotice error={ask.error} title="Вопрос не выполнен" />
        ) : null}

        {allowed ? (
          <div className="sticky bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-10 mt-auto bg-white/95 pb-2 pt-2 backdrop-blur md:static md:bg-transparent md:p-0 md:backdrop-blur-none">
            <Composer
              value={text}
              onChange={setText}
              onSubmit={() => void submit()}
              pending={ask.isPending}
              onCancel={() => ask.cancel()}
              placeholder="Продолжить диалог…"
            />
          </div>
        ) : (
          <Card>
            <EmptyState title="Нельзя задавать вопросы">
              У вас есть доступ к диалогу, но не к вопросам. Права описаны в настройках.
            </EmptyState>
          </Card>
        )}

        <div ref={endRef} />
      </div>

      {active ? (
        <CitationDialog
          citation={active}
          title={titles.get(active.document_id) ?? 'Документ'}
          onClose={() => setSelected(null)}
        />
      ) : (
        <aside className="hidden self-start rounded-xl border border-dashed border-neutral-300 px-4 py-6 text-sm text-neutral-500 lg:block">
          Нажмите на номер источника под ответом, чтобы прочитать страницу документа и открыть её
          целиком.
        </aside>
      )}
    </div>
  )
}
