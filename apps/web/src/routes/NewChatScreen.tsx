import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useMemo, useState } from 'react'

import { can, useDocuments, useLiveAsk, useMe, usePipeline } from '@/api/queries'
import type { DocumentRef } from '@/components/Answer'
import { LiveAnswer } from '@/components/Chat'
import { Composer } from '@/components/Composer'
import { RecentDialogs } from '@/components/RecentDialogs'
import { RequestSettings } from '@/components/RequestSettings'
import { EmptyState, ErrorNotice } from '@/components/ui'
import { isCancelled } from '@/lib/errors'
import { citationKey } from '@/lib/citation'
import { KEEP_PLACE } from '@/lib/nav'
import { corpusPages, documentName, documentOption, documentsLabel } from '@/lib/format'
import { newSessionId } from '@/lib/ids'
import type { ChatSearch } from '@/lib/search'
import { BOUNDS } from '@/lib/wire'
import { usePageTitle } from '@/hooks/usePageTitle'

export function NewChatScreen() {
  usePageTitle()
  const me = useMe()
  const ask = useLiveAsk()
  // The deeper search is a property of the deployment: a knob that `auto` cannot honour
  // is not drawn, and the refusal of a one-answerer pipeline stays a plain refusal.
  const pipeline = usePipeline()
  const canEscalate = Boolean(pipeline.data?.escalation) && can(me.data, 'ask')
  const navigate = useNavigate()
  // The picker needs names, and one page covers a normal corpus; a document that is
  // missing from it still keeps its id in the link and is named honestly in the chip.
  const corpus = useDocuments(undefined, 200)
  // A search can hand over its question and the documents it was narrowed to.
  const params = useSearch({ from: '/' })
  const docs = params.docs ?? []
  const [query, setQuery] = useState(params.q ?? '')

  const allowed = can(me.data, 'ask')
  const canEdit = can(me.data, 'ingest')
  const corpusEmpty = corpus.data?.total === 0
  // One mapping for every document row: the picker, the chips and the index all name a
  // document the same way (`lib/format`).
  const options = useMemo(
    () => (corpus.data?.documents ?? []).map(documentOption),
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
      ...KEEP_PLACE,
    })
  }

  // The scope is a bounded list on the wire: a picker that built a longer one built a
  // request the server answers with a 400.
  const scopeFull = docs.length >= BOUNDS.maxFilterDocuments

  function addDocument(id: string) {
    if (scopeFull || docs.includes(id)) return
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
        escalation: params.escalation === 'auto' ? 'auto' : 'off',
      })
      // A stopped turn never becomes a dialogue: nothing was recorded.
      if (!answer) return
    } catch {
      setQuery(text)
      return
    }
    await navigate({ to: '/chat/$sessionId', params: { sessionId } })
  }

  // While a turn runs the screen is already the dialogue it is about to become: the hero
  // states what this page is for, and that question has been asked. So the heading goes,
  // the turn comes first, and the composer moves to the bottom edge — the reader's eye
  // goes question, progress, answer, and finds the field where every next question will be.
  const asking = ask.live !== null

  const composer = (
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
      autoFocus={!asking}
      placeholder="Например: какие сроки оплаты указаны в договоре?"
      documents={options}
      selected={selected}
      onAddDocument={addDocument}
      scopeFull={scopeFull}
      onRemoveDocument={removeDocument}
      settings={
        <RequestSettings
          value={params}
          hasDocuments={docs.length > 0}
          deepAvailable={canEscalate}
          onChange={narrow}
        />
      }
    />
  )

  return (
    <div className="grid content-start items-start gap-10 md:flex-1 lg:grid-cols-[minmax(0,var(--container-measure))_20rem] xl:grid-cols-[minmax(0,var(--container-measure))_22rem] lg:justify-center lg:gap-14 2xl:grid-cols-[15rem_minmax(0,var(--container-measure))_20rem] 2xl:gap-12">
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

      <div
        className={`min-w-0 2xl:order-2 ${
          asking
            ? // `self-stretch` overrides the grid's `items-start`: the column has to reach the
              // window's bottom edge for the dock to sit on it. That bottom edge exists only
              // on a wide screen, where the dialogue and its index stand side by side and
              // the column is the screen. A one-column grid below `lg` has no second row to
              // trade with, so `70dvh` there was a rectangle of nothing under the composer —
              // the dock is `fixed` on a phone and `sticky` on a desktop, and neither needs
              // the height invented for it.
              'flex w-full flex-col gap-6 self-stretch lg:min-h-[70dvh]'
            : 'space-y-7'
        }`}
      >
        {/* No line under the question. It said what the screen below it does and repeated
            the word "документы" the heading had just used; the answer and the page it came
            from are what the next screen shows, not a promise the first screen makes.
            While a turn runs the heading goes: the page has stated what it is for, and the
            question has been asked. */}
        {asking ? null : (
          <header className="border-b border-rule pb-6">
            {/* The entrance sets the question in the display size, on two lines' worth of
                measure: 18ch is where the phrase breaks the way a question does. */}
            <h1
              className="max-w-[18ch] font-serif text-display leading-[1.12] tracking-[-0.01em] text-ink sm:text-hero" /* design-allow: R3 ADR-0064 */
            >
              Что найти в документах?
            </h1>
          </header>
        )}

        {corpusEmpty ? (
          <p className="text-body text-ink-soft">
            Документов пока нет.{' '}
            {canEdit ? (
              <>
                <Link
                  to="/queue"
                  className="font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 can-hover:decoration-ink"
                >
                  Добавьте документы
                </Link>
                , и ассистент сможет по ним отвечать.
              </>
            ) : (
              'Их загружает тот, у кого есть право загрузки.'
            )}
          </p>
        ) : null}

        {corpus.isError ? (
          <ErrorNotice
            error={corpus.error}
            title="Документы не загрузились"
            onRetry={() => void corpus.refetch()}
          />
        ) : null}

        {/* The chips already say which documents are selected; only the mode that keeps
            them as context while asking the whole corpus needs a sentence. */}
        {docs.length > 0 && !strict ? (
          <p className="text-small text-ink-soft">
            Выбрано: {documentsLabel(docs.length)}, но вопрос идёт по всем документам.
          </p>
        ) : null}

        {allowed && !asking ? composer : null}

        {!allowed ? (
          <EmptyState title="Нельзя задавать вопросы">
            Ваш доступ не включает вопросы к документам. Попросите администратора его расширить.
          </EmptyState>
        ) : null}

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

        {/* While the turn runs, the field waits at the bottom edge the follow-up question
            will use on the dialogue screen — and while the answer is coming it is a stop
            bar, not an empty form. The page does not move at the moment it navigates. */}
        {allowed && asking ? (
          <div className="composer-dock fixed inset-x-0 bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-10 border-t border-rule bg-paper px-4 pb-2 pt-2 md:sticky md:bottom-0 md:mt-auto md:border-0 md:px-0 md:pb-3 md:pt-3">
            <div className="mx-auto w-full max-w-7xl">{composer}</div>
          </div>
        ) : null}
      </div>

      <aside className="min-w-0 lg:sticky lg:top-20 2xl:order-3">
        <RecentDialogs />
      </aside>
    </div>
  )
}
