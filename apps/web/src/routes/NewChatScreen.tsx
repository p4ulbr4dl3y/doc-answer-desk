import { Link, useNavigate } from '@tanstack/react-router'
import { useState } from 'react'

import { can, useAsk, useMe, useSessions } from '@/api/queries'
import { Composer } from '@/components/Composer'
import { Badge, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { formatDate } from '@/lib/format'
import { newSessionId } from '@/lib/ids'

export function NewChatScreen() {
  const me = useMe()
  const ask = useAsk()
  const navigate = useNavigate()
  const sessions = useSessions(10)
  const [query, setQuery] = useState('')

  const allowed = can(me.data, 'ask')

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
      <div className="space-y-4">
        <header>
          <h1 className="text-2xl font-semibold tracking-tight">Спросите корпус</h1>
          <p className="mt-1 text-sm text-neutral-600">
            Ответ приходит с цитатами: документ, страницы и текст фрагмента. Диалог сохраняется на
            сервере, ссылку можно передать.
          </p>
        </header>

        {allowed ? (
          <Composer
            value={query}
            onChange={setQuery}
            onSubmit={() => void submit()}
            pending={ask.isPending}
            autoFocus
            placeholder="Например: какие сроки оплаты указаны в договоре?"
          />
        ) : (
          <Card>
            <EmptyState title="Нет права ask">
              Токен не содержит область <span className="font-mono">ask</span>. Список прав виден в
              настройках.
            </EmptyState>
          </Card>
        )}

        {ask.isError ? <ErrorNotice error={ask.error} title="Вопрос не выполнен" /> : null}

        <p className="text-xs text-neutral-500">
          Первый вопрос создаёт новую сессию. Дальше диалог продолжается на её странице.
        </p>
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
                    className="block px-4 py-3 transition-colors hover:bg-neutral-50"
                  >
                    <p className="line-clamp-2 text-sm text-neutral-900">{session.title}</p>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-neutral-500">
                      <span>{formatDate(session.started_at)}</span>
                      {session.model ? <Badge>{session.model}</Badge> : null}
                    </div>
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
