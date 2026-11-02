import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useMemo, useState } from 'react'

import { can, useDocuments, useLiveAsk, useMe, useSessions } from '@/api/queries'
import type { DocumentRef } from '@/components/Answer'
import { LiveAnswer } from '@/components/Chat'
import { Composer } from '@/components/Composer'
import { RequestSettings } from '@/components/RequestSettings'
import { Button, EmptyState, ErrorNotice, Skeleton } from '@/components/ui'
import { isCancelled } from '@/lib/errors'
import { citationKey } from '@/lib/citation'
import {
  corpusPages,
  documentName,
  documentsDative,
  documentsLabel,
  fileLabel,
  formatDate,
} from '@/lib/format'
import { newSessionId } from '@/lib/ids'
import type { ChatSearch } from '@/lib/search'
import { usePageTitle } from '@/lib/title'

export function NewChatScreen() {
  usePageTitle()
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
        // The picker decides when to print it: only where two names are the same.
        meta: fileLabel(doc.source_name || doc.source || '') || undefined,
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
      refs.set(doc.document_id, {
        title: documentName(doc),
        missing: false,
        pages: doc.page_to - doc.page_from + 1,
      })
    }
    return refs
  }, [corpus.data?.documents])
  const strict = docs.length > 0 && params.strict !== false
  const pagesInCorpus = corpusPages(corpus.data?.documents, corpus.data?.total)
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
    <div className="grid items-start gap-10 lg:grid-cols-[minmax(0,var(--container-measure))_20rem] lg:justify-center lg:gap-14 2xl:grid-cols-[15rem_minmax(0,var(--container-measure))_20rem] 2xl:gap-12">
      {/* The left margin carries what the question is asked against: the corpus. It is a
          fact, not a prompt suggestion, and it sits where the dialogue's index sits, so
          the text keeps one place on the screen from the first visit onward. */}
      <aside className="hidden 2xl:order-1 2xl:block">
        <div className="sticky top-20 space-y-2.5">
          <h2 className="rule-label">Корпус</h2>
          {corpus.data ? (
            <p className="numeric font-mono text-caption leading-5 text-ink-soft">
              {documentsLabel(corpus.data.total)}
              {pagesInCorpus ? (
                <>
                  <br />
                  {pagesInCorpus}
                </>
              ) : null}
            </p>
          ) : null}
        </div>
      </aside>

      <div className="min-w-0 space-y-7 2xl:order-2">
        {/* No line under the question. It said what the screen below it does and repeated
            the word "документы" the heading had just used; the answer and the page it came
            from are what the next screen shows, not a promise the first screen makes. */}
        <header className="border-b border-rule pb-6">
          <h1 className="max-w-[18ch] font-serif text-display leading-[1.12] tracking-[-0.01em] text-ink sm:text-hero">
            Что найти в документах?
          </h1>
        </header>

        {corpusEmpty ? (
          <p className="text-body text-ink-soft">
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
          <p className="text-small text-ink-soft">
            {strict
              ? `Вопрос только по ${documentsDative(docs.length)}.`
              : `Выбрано: ${documentsLabel(docs.length)}, но вопрос идёт по всем документам.`}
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
              Ваш доступ не включает вопросы к документам. Попросите администратора его расширить.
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

      <aside className="min-w-0 lg:sticky lg:top-20 2xl:order-3">
        <h2 className="rule-label border-b border-rule pb-2">Недавние диалоги</h2>
        {sessions.isPending ? <Skeleton rows={3} className="py-3" /> : null}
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
            /* A heading over nothing is indistinguishable from a load that failed. The
               empty state states the fact and the next step in the length of one row. */
            <p className="py-3 text-small leading-5 text-ink-faint">
              Пока ни одного диалога. Первый вопрос появится здесь.
            </p>
          ) : (
            <>
              <ul className="divide-y divide-rule">
                {sessions.data.pages.flatMap((page) =>
                  page.sessions.map((session) => (
                    <li key={session.session_id}>
                      <Link
                        to="/chat/$sessionId"
                        params={{ sessionId: session.session_id }}
                        className="group -mx-2 block min-h-14 rounded-control px-2 py-3 transition-colors duration-150 ease-out-quick hover:bg-sheet"
                      >
                        <p className="line-clamp-2 text-small leading-5 text-ink group-hover:underline group-hover:decoration-marker group-hover:decoration-2 group-hover:underline-offset-4">
                          {session.title}
                        </p>
                        <p className="numeric mt-1 font-mono text-caption text-ink-faint">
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
