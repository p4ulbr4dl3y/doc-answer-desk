import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useMemo, useState } from 'react'

import { can, useDocuments, useLiveAsk, useMe, useSessions } from '@/api/queries'
import type { DocumentRef } from '@/components/Answer'
import { LiveAnswer } from '@/components/Chat'
import { Composer } from '@/components/Composer'
import { RequestSettings } from '@/components/RequestSettings'
import { Button, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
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
    <div className="grid items-start gap-10 lg:grid-cols-[minmax(0,1fr)_16rem] lg:gap-14">
      <div className="min-w-0 space-y-7">
        <header className="space-y-3 border-b border-rule pb-6">
          <h1 className="max-w-[18ch] font-serif text-[32px] leading-[1.1] tracking-[-0.01em] text-ink sm:text-[40px]">
            Что найти в документах?
          </h1>
          <p className="max-w-md text-[14px] leading-6 text-ink-soft">
            Ассистент ответит по документам и покажет страницу-источник.
          </p>
          <p className="numeric font-mono text-[12px] text-ink-faint">
            {corpus.data ? `${documentsLabel(corpus.data.total)} в корпусе` : 'Локальный корпус'}
          </p>
        </header>

        {corpusEmpty ? (
          <p className="text-sm text-ink-soft">
            Документов пока нет.{' '}
            <Link
              to="/queue"
              className="font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 hover:decoration-ink"
            >
              Добавьте документы
            </Link>
            , и ассистент сможет по ним отвечать.
          </p>
        ) : null}

        {docs.length > 0 ? (
          <p className="text-[13px] text-ink-soft">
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
          <div className="rounded-panel border border-rule bg-sheet">
            <EmptyState title="Нельзя задавать вопросы">
              У ключа доступа нет права на вопросы. Обратитесь к тому, кто выдал ключ.
            </EmptyState>
          </div>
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

      <aside className="min-w-0 lg:sticky lg:top-20">
        <h2 className="rule-label border-b border-rule pb-2">Недавние диалоги</h2>
        {sessions.isPending ? (
          <div className="py-6">
            <Spinner label="Загружаю историю…" />
          </div>
        ) : null}
        {sessions.isError ? (
          <div className="py-4">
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
              <ul className="divide-y divide-rule">
                {sessions.data.pages.flatMap((page) =>
                  page.sessions.map((session) => (
                    <li key={session.session_id}>
                      <Link
                        to="/chat/$sessionId"
                        params={{ sessionId: session.session_id }}
                        className="group block min-h-14 py-3 transition-colors duration-150 ease-out-quick"
                      >
                        <p className="line-clamp-2 text-[13.5px] leading-5 text-ink group-hover:underline group-hover:decoration-marker group-hover:decoration-2 group-hover:underline-offset-4">
                          {session.title}
                        </p>
                        <p className="numeric mt-1 font-mono text-[11px] text-ink-faint">
                          {formatDate(session.started_at)}
                        </p>
                      </Link>
                    </li>
                  )),
                )}
              </ul>
              {sessions.hasNextPage ? (
                <div className="border-t border-rule pt-3">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => void sessions.fetchNextPage()}
                    disabled={sessions.isFetchingNextPage}
                  >
                    {sessions.isFetchingNextPage ? 'Загружаю…' : 'Показать ещё'}
                  </Button>
                </div>
              ) : null}
            </>
          )
        ) : null}
      </aside>
    </div>
  )
}
