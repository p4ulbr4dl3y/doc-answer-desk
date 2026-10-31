import { Link, useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'

import { can, useAsk, useDocumentLookup, useDocuments, useMe, useSession } from '@/api/queries'
import type { Citation } from '@/api/types'
import type { DocumentRef } from '@/components/Answer'
import { ChatMessages } from '@/components/Chat'
import { CitationDialog } from '@/components/CitationDialog'
import { Composer } from '@/components/Composer'
import { RequestSettings } from '@/components/RequestSettings'
import { Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { isCancelled } from '@/lib/errors'
import { documentName, documentNames, documentsLabel, formatDate } from '@/lib/format'
import type { ChatSearch } from '@/lib/search'

export function SessionScreen() {
  const { sessionId } = useParams({ from: '/chat/$sessionId' })
  const params = useSearch({ from: '/chat/$sessionId' })
  const navigate = useNavigate()
  const me = useMe()
  const ask = useAsk()
  const detail = useSession(sessionId)
  // One corpus page is enough to name most citations; the rest are looked up by id below.
  const corpus = useDocuments(undefined, 200)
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

  const known = useMemo(() => documentNames(corpus.data?.documents ?? []), [corpus.data?.documents])
  // A citation stores an id, not a name. Documents outside the loaded corpus page are
  // looked up once each: an empty window is the honest "removed or reindexed" answer.
  const unknown = useMemo(() => {
    // Wait for the corpus page: otherwise every citation is "unknown" for one render and
    // a long dialogue fires a request per document before the names arrive.
    if (corpus.isPending) return []
    const ids = new Set<string>()
    for (const message of messages) {
      for (const citation of message.citations) {
        if (!known.has(citation.document_id)) ids.add(citation.document_id)
      }
    }
    return [...ids]
  }, [messages, known, corpus.isPending])
  const lookups = useDocumentLookup(unknown)
  const documents = useMemo(() => {
    const refs = new Map<string, DocumentRef>()
    for (const [documentId, title] of known) refs.set(documentId, { title, missing: false })
    unknown.forEach((documentId, index) => {
      const data = lookups[index]?.data
      if (!data) {
        refs.set(documentId, { title: null, missing: false })
      } else if (data.page_count === 0) {
        refs.set(documentId, { title: null, missing: true })
      } else {
        refs.set(documentId, { title: documentName(data), missing: false })
      }
    })
    return refs
  }, [known, unknown, lookups])

  const active = selected?.sessionId === sessionId ? selected.citation : null
  const allowed = can(me.data, 'ask')

  const docs = params.docs ?? []
  const options = useMemo(
    () =>
      (corpus.data?.documents ?? []).map((doc) => ({
        id: doc.document_id,
        name: documentName(doc),
      })),
    [corpus.data?.documents],
  )
  const chosen = docs.map(
    (id) => options.find((option) => option.id === id) ?? { id, name: 'Документ' },
  )
  const strict = docs.length > 0 && params.strict !== false

  function narrow(patch: ChatSearch) {
    void navigate({
      to: '/chat/$sessionId',
      params: { sessionId },
      search: (prev) => ({ ...prev, q: text.trim() || undefined, ...patch }),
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

  // Follow new answers. Loading older pages does not change the last seq, so the reader
  // stays where they were instead of being thrown to the bottom.
  useEffect(() => {
    endRef.current?.scrollIntoView({ block: 'nearest' })
  }, [lastSeq])

  async function submit() {
    const query = text.trim()
    if (!query || ask.isPending || !allowed) return
    try {
      await ask.mutateAsync({
        query,
        session: sessionId,
        documentIds: strict ? docs : [],
        k: params.k,
        candidates: params.candidates,
        maxPerDocument: params.max_per_document,
      })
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
              documents={documents}
              onSelect={(citation) => setSelected({ sessionId, citation })}
            />
          </>
        ) : null}

        {ask.isError && !isCancelled(ask.error) ? (
          <ErrorNotice error={ask.error} title="Вопрос не выполнен" />
        ) : null}

        {/* The composer is pinned above the tab bar on a phone; the spacer lets the last
            answer scroll clear of it. On desktop it stays in the column flow. */}
        {allowed ? (
          <div
            aria-hidden="true"
            className="h-[calc(2.25rem+env(safe-area-inset-bottom))] md:hidden"
          />
        ) : null}

        {allowed ? (
          <div className="fixed inset-x-0 bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-10 bg-white/95 px-4 pb-2 pt-2 backdrop-blur md:static md:mt-auto md:bg-transparent md:p-0 md:backdrop-blur-none">
            <div className="mx-auto w-full max-w-7xl">
              {docs.length > 0 ? (
                <p className="mb-1 px-1 text-xs text-neutral-600">
                  {strict
                    ? `Вопрос только по ${documentsLabel(docs.length)}.`
                    : `Выбрано ${documentsLabel(docs.length)}, но вопрос идёт по всем документам.`}
                </p>
              ) : null}
              <Composer
                value={text}
                onChange={setText}
                onSubmit={() => void submit()}
                pending={ask.isPending}
                onCancel={() => ask.cancel()}
                placeholder="Продолжить диалог…"
                documents={options}
                selected={chosen}
                onAddDocument={addDocument}
                onRemoveDocument={removeDocument}
                settings={
                  <RequestSettings
                    value={params}
                    hasDocuments={docs.length > 0}
                    onChange={narrow}
                  />
                }
              />
            </div>
          </div>
        ) : (
          <Card>
            <EmptyState title="Нельзя задавать вопросы">
              У вас есть доступ к диалогу, но не к вопросам. Обратитесь к тому, кто выдал ключ.
            </EmptyState>
          </Card>
        )}

        <div ref={endRef} />
      </div>

      {active ? (
        <CitationDialog
          citation={active}
          document={documents.get(active.document_id)}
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
