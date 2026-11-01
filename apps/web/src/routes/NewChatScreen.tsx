import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useMemo, useState } from 'react'

import { can, useDocuments, useLiveAsk, useMe, useSessions } from '@/api/queries'
import type { DocumentRef } from '@/components/Answer'
import { LiveAnswer } from '@/components/Chat'
import { Composer } from '@/components/Composer'
import { RequestSettings } from '@/components/RequestSettings'
import { Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { isCancelled } from '@/lib/errors'
import { citationKey } from '@/lib/citation'
import { documentName, documentsLabel, formatDate } from '@/lib/format'
import { newSessionId } from '@/lib/ids'
import type { ChatSearch } from '@/lib/search'

export function NewChatScreen() {
  const me = useMe()
  const ask = useLiveAsk()
  const navigate = useNavigate()
  const sessions = useSessions(20)
  // The picker needs names, and one page covers a normal corpus; a document that is
  // missing from it still keeps its id in the link and is named honestly in the chip.
  const corpus = useDocuments(undefined, 200)
  // A search can hand over its question and the documents it was narrowed to.
  const params = useSearch({ from: '/' })
  const docs = params.docs ?? []
  const [query, setQuery] = useState(params.q ?? '')

  const allowed = can(me.data, 'ask')
  const corpusEmpty = corpus.data?.total === 0
  const options = useMemo(
    () =>
      (corpus.data?.documents ?? []).map((doc) => ({
        id: doc.document_id,
        name: documentName(doc),
      })),
    [corpus.data?.documents],
  )
  const selected = docs.map(
    (id) => options.find((option) => option.id === id) ?? { id, name: 'Документ' },
  )
  // The live answer names the newest citations from the corpus page already loaded.
  const documents = useMemo(() => {
    const refs = new Map<string, DocumentRef>()
    for (const doc of corpus.data?.documents ?? []) {
      refs.set(doc.document_id, { title: documentName(doc), missing: false })
    }
    return refs
  }, [corpus.data?.documents])
  const strict = docs.length > 0 && params.strict !== false

  function narrow(patch: ChatSearch) {
    void navigate({
      to: '/',
      search: (prev) => ({ ...prev, q: query.trim() || undefined, ...patch }),
      replace: true,
    })
  }

  function addDocument(id: string) {
    narrow({ docs: [...docs, id] })
  }

  function removeDocument(id: string) {
    const rest = docs.filter((value) => value !== id)
    narrow({ docs: rest.length > 0 ? rest : undefined })
  }

  async function submit() {
    const text = query.trim()
    if (!text || ask.pending || !allowed) return
    const sessionId = newSessionId()
    setQuery('')
    try {
      const answer = await ask.ask({
        query: text,
        session: sessionId,
        documentIds: strict ? docs : [],
        k: params.k,
        candidates: params.candidates,
        maxPerDocument: params.max_per_document,
      })
      // A stopped turn never becomes a dialogue: nothing was recorded.
      if (!answer) return
    } catch {
      setQuery(text)
      return
    }
    await navigate({ to: '/chat/$sessionId', params: { sessionId } })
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
          <p className="text-sm text-neutral-700">
            {strict
              ? `Вопрос только по ${documentsLabel(docs.length)}.`
              : `Выбрано ${documentsLabel(docs.length)}, но вопрос идёт по всем документам.`}
          </p>
        ) : null}

        {allowed ? (
          <Composer
            value={query}
            onChange={setQuery}
            onSubmit={() => void submit()}
            pending={ask.pending}
            onCancel={() => {
              const asked = ask.live?.query
              ask.cancel()
              if (asked && !query.trim()) setQuery(asked)
            }}
            autoFocus
            placeholder="Например: какие сроки оплаты указаны в договоре?"
            documents={options}
            selected={selected}
            onAddDocument={addDocument}
            onRemoveDocument={removeDocument}
            settings={
              <RequestSettings value={params} hasDocuments={docs.length > 0} onChange={narrow} />
            }
          />
        ) : (
          <Card>
            <EmptyState title="Нельзя задавать вопросы">
              У ключа доступа нет права на вопросы. Обратитесь к тому, кто выдал ключ.
            </EmptyState>
          </Card>
        )}

        {ask.error && !isCancelled(ask.error) ? (
          <ErrorNotice error={ask.error} title="Вопрос не выполнен" />
        ) : null}

        {ask.live ? (
          <LiveAnswer
            turn={ask.live}
            documents={documents}
            onSelect={(citation) => {
              const open = params.open ?? []
              const key = citationKey(citation)
              narrow({
                open: open.includes(key) ? open : [...open, key],
                tab: key,
              })
            }}
          />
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
