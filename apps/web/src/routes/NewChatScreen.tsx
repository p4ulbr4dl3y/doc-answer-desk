import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useState } from 'react'

import { can, useAsk, useDocuments, useMe, useSessions } from '@/api/queries'
import { Composer } from '@/components/Composer'
import { Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { isCancelled } from '@/lib/errors'
import { documentsLabel, formatDate } from '@/lib/format'
import { newSessionId } from '@/lib/ids'

export function NewChatScreen() {
  const me = useMe()
  const ask = useAsk()
  const navigate = useNavigate()
  const sessions = useSessions(20)
  // The chat does not list the corpus: one row is enough to learn whether there is
  // anything to ask about at all.
  const corpus = useDocuments(undefined, 1)
  // A search can hand over its question and the documents it was narrowed to; the picker
  // that edits this filter lives in the composer task.
  const params = useSearch({ from: '/' })
  const docs = params.docs ?? []
  const [query, setQuery] = useState(params.q ?? '')

  const allowed = can(me.data, 'ask')
  const corpusEmpty = corpus.data?.total === 0

  async function submit() {
    const text = query.trim()
    if (!text || ask.isPending || !allowed) return
    const sessionId = newSessionId()
    try {
      await ask.mutateAsync({ query: text, session: sessionId, documentIds: docs, k: params.k })
      setQuery('')
      await navigate({ to: '/chat/$sessionId', params: { sessionId } })
    } catch {
      // `ask.error` is rendered next to the composer; the navigation must not happen.
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <div className="space-y-6">
        <header className="pt-2 sm:pt-6">
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
            Что найти в документах?
          </h1>
          <p className="mt-2 max-w-xl text-sm text-neutral-600">
            Ассистент ответит по документам и покажет страницу-источник.
          </p>
        </header>

        {corpusEmpty ? (
          <p className="text-sm text-neutral-500">
            Документов пока нет.{' '}
            <Link
              to="/queue"
              className="font-medium text-sky-800 underline-offset-2 hover:underline"
            >
              Добавьте документы
            </Link>
            , и ассистент сможет по ним отвечать.
          </p>
        ) : null}

        {docs.length > 0 ? (
          <p className="flex flex-wrap items-center gap-2 text-sm text-neutral-700">
            <span>Вопрос только по {documentsLabel(docs.length)}.</span>
            <Link
              to="/"
              search={query.trim() ? { q: query } : {}}
              className="font-medium text-sky-800 underline-offset-2 hover:underline"
            >
              Снять фильтр
            </Link>
          </p>
        ) : null}

        {allowed ? (
          <Composer
            value={query}
            onChange={setQuery}
            onSubmit={() => void submit()}
            pending={ask.isPending}
            onCancel={() => ask.cancel()}
            autoFocus
            placeholder="Например: какие сроки оплаты указаны в договоре?"
          />
        ) : (
          <Card>
            <EmptyState title="Нельзя задавать вопросы">
              У ключа доступа нет права на вопросы. Обратитесь к тому, кто выдал ключ.
            </EmptyState>
          </Card>
        )}

        {ask.isError && !isCancelled(ask.error) ? (
          <ErrorNotice error={ask.error} title="Вопрос не выполнен" />
        ) : null}
      </div>

      <Card title="Недавние диалоги" className="self-start">
        {sessions.isPending ? (
          <div className="px-4 py-6">
            <Spinner label="Загружаю историю…" />
          </div>
        ) : null}
        {sessions.isError ? (
          <div className="px-4 py-4">
            <ErrorNotice
              error={sessions.error}
              title="История не загрузилась"
              onRetry={() => void sessions.refetch()}
            />
          </div>
        ) : null}
        {sessions.data ? (
          sessions.data.pages[0]?.sessions.length === 0 ? (
            <EmptyState title="Пока нет диалогов">Первый вопрос появится здесь.</EmptyState>
          ) : (
            <>
              <ul className="divide-y divide-neutral-200">
                {sessions.data.pages.flatMap((page) =>
                  page.sessions.map((session) => (
                    <li key={session.session_id}>
                      <Link
                        to="/chat/$sessionId"
                        params={{ sessionId: session.session_id }}
                        className="block min-h-14 px-4 py-3 transition-colors hover:bg-neutral-50"
                      >
                        <p className="line-clamp-2 text-sm text-neutral-900">{session.title}</p>
                        <p className="mt-1 text-xs text-neutral-500">
                          {formatDate(session.started_at)}
                        </p>
                      </Link>
                    </li>
                  )),
                )}
              </ul>
              {sessions.hasNextPage ? (
                <footer className="border-t border-neutral-200 px-4 py-3">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => void sessions.fetchNextPage()}
                    disabled={sessions.isFetchingNextPage}
                  >
                    {sessions.isFetchingNextPage ? 'Загружаю…' : 'Показать ещё'}
                  </Button>
                </footer>
              ) : null}
            </>
          )
        ) : null}
      </Card>
    </div>
  )
}
