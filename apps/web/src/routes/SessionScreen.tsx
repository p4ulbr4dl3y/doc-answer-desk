import { Link, useParams } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'

import { can, useAsk, useMe, useSession } from '@/api/queries'
import type { Citation } from '@/api/types'
import { ChatMessages, CitationPanel } from '@/components/Chat'
import { Composer } from '@/components/Composer'
import { Badge, Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { formatDate, shortId } from '@/lib/format'

export function SessionScreen() {
  const { sessionId } = useParams({ from: '/chat/$sessionId' })
  const me = useMe()
  const ask = useAsk()
  const detail = useSession(sessionId)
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
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_24rem]">
      <div className="flex min-h-[70dvh] min-w-0 flex-col gap-5">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="truncate text-lg font-semibold">{session?.title ?? 'Диалог'}</h1>
            <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-neutral-500">
              <Link to="/" className="font-medium text-sky-800 underline-offset-2 hover:underline">
                Новый диалог
              </Link>
              <span className="font-mono">{shortId(sessionId, 12)}</span>
              {session ? <span>{formatDate(session.started_at)}</span> : null}
              {session?.model ? <Badge>{session.model}</Badge> : null}
            </div>
          </div>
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
              activeChunkId={active?.chunk_id}
              onSelect={(citation) => setSelected({ sessionId, citation })}
            />
          </>
        ) : null}

        {ask.isError ? <ErrorNotice error={ask.error} title="Вопрос не выполнен" /> : null}

        {allowed ? (
          <div className="mt-auto">
            <Composer
              value={text}
              onChange={setText}
              onSubmit={() => void submit()}
              pending={ask.isPending}
              placeholder="Продолжить диалог…"
            />
          </div>
        ) : (
          <Card>
            <EmptyState title="Нет права ask">
              Этот токен может читать диалог, но не задавать вопросы.
            </EmptyState>
          </Card>
        )}

        <div ref={endRef} />
      </div>

      {active ? (
        <CitationPanel citation={active} onClose={() => setSelected(null)} />
      ) : (
        <aside className="hidden self-start rounded-xl border border-dashed border-neutral-300 px-4 py-6 text-sm text-neutral-500 lg:block">
          Нажмите на цитату под ответом, чтобы увидеть страницы документа. Окно страниц открывается
          ссылкой и переживает перезагрузку.
        </aside>
      )}
    </div>
  )
}
