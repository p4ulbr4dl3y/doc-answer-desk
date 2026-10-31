import { Link, useNavigate } from '@tanstack/react-router'
import { useMemo, useState } from 'react'

import { can, documentsOf, useAsk, useCorpusIndex, useMe, useSessions } from '@/api/queries'
import { Composer } from '@/components/Composer'
import { Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { isCancelled } from '@/lib/errors'
import { documentsLabel, formatDate } from '@/lib/format'
import { newSessionId } from '@/lib/ids'
import { CORPUS_PAGE_SIZE } from '@/lib/search'

export function NewChatScreen() {
  const me = useMe()
  const ask = useAsk()
  const navigate = useNavigate()
  const sessions = useSessions(10)
  const corpus = useCorpusIndex()
  const [query, setQuery] = useState('')

  const allowed = can(me.data, 'ask')

  const documents = useMemo(() => documentsOf(corpus.data), [corpus.data])

  async function submit() {
    const text = query.trim()
    if (!text || ask.isPending || !allowed) return
    const sessionId = newSessionId()
    try {
      await ask.mutateAsync({ query: text, session: sessionId })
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
            Ассистент ищет по проиндексированному корпусу, отвечает своими словами и показывает
            страницу, откуда взял ответ.
          </p>
        </header>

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
              У ключа доступа нет права на вопросы. Права описаны в настройках.
            </EmptyState>
          </Card>
        )}

        {ask.isError && !isCancelled(ask.error) ? (
          <ErrorNotice error={ask.error} title="Вопрос не выполнен" />
        ) : null}

        <section aria-labelledby="corpus-heading">
          <h2 id="corpus-heading" className="text-sm font-medium text-neutral-900">
            {corpus.isPending
              ? 'Загружаю корпус…'
              : `В корпусе ${documentsLabel(documents.length)}`}
          </h2>
          <Link
            to="/corpus"
            search={{ limit: CORPUS_PAGE_SIZE }}
            className="mt-2 inline-flex min-h-11 items-center px-2 text-xs font-medium text-sky-800 underline-offset-2 hover:underline"
          >
            Открыть корпус
          </Link>
        </section>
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
          sessions.data.sessions.length === 0 ? (
            <EmptyState title="Пока нет диалогов">Первый вопрос появится здесь.</EmptyState>
          ) : (
            <ul className="divide-y divide-neutral-200">
              {sessions.data.sessions.map((session) => (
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
              ))}
            </ul>
          )
        ) : null}
      </Card>
    </div>
  )
}
