import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useMemo } from 'react'

import { can, useDocuments, useLiveAsk, useMe } from '@/api/queries'
import type { Citation } from '@/api/types'
import { LiveAnswer } from '@/components/Chat'
import { Composer } from '@/components/Composer'
import { PanelErrorBoundary } from '@/components/PanelErrorBoundary'
import { RecentDialogs } from '@/components/RecentDialogs'
import { EmptyState, ErrorNotice } from '@/components/ui'
import { VerificationDock } from '@/components/VerificationDock'
import { useSessionSources } from '@/features/session/hooks/useSessionSources'
import { isCancelled } from '@/lib/errors'
import { citationKey } from '@/lib/citation'
import { KEEP_PLACE } from '@/lib/nav'
import { corpusPages, documentOption, documentsLabel } from '@/lib/format'
import { newSessionId } from '@/lib/ids'
import type { ChatSearch } from '@/lib/search'
import { liveCitations } from '@/lib/session'
import { BOUNDS } from '@/lib/wire'
import { useDraft } from '@/hooks/useDraft'
import { usePageTitle } from '@/hooks/usePageTitle'

export function NewChatScreen() {
  usePageTitle()
  const me = useMe()
  const ask = useLiveAsk()
  const navigate = useNavigate()
  // The picker needs names, and one page covers a normal corpus; a document that is
  // missing from it still keeps its id in the link and is named honestly in the chip.
  const corpus = useDocuments(undefined, 200)
  // A search can hand over its question and the documents it was narrowed to.
  const params = useSearch({ from: '/' })
  const docs = params.docs ?? []
  const [query, setQuery] = useDraft('new', params.q)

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
  // The live turn names its own citations and claims from the stream.
  const fromLive = useMemo(() => liveCitations(ask.live), [ask.live])
  const sources = useSessionSources({ shown: [], fromLive, live: ask.live })
  const openKeys = useMemo(() => (Array.isArray(params.open) ? params.open : []), [params.open])
  const openCitations = openKeys
    .map((key) => sources.byKey.get(key))
    .filter((citation): citation is Citation => citation !== undefined)
  const activeKey = openCitations.some((citation) => {
    const key = citationKey(citation)
    return (
      key === params.tab ||
      `${citation.document_id}:${citation.page_from}:${citation.page_to}` === params.tab
    )
  })
    ? (params.tab ?? null)
    : openCitations.length > 0
      ? citationKey(openCitations[openCitations.length - 1]!)
      : null
  const openKeySet = useMemo(() => new Set(openKeys), [openKeys])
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
    if (!text || !allowed) return
    const sessionId = newSessionId()
    setQuery('')
    await navigate({
      to: '/chat/$sessionId',
      params: { sessionId },
      search: {
        q: text,
        docs: docs.length > 0 ? docs : undefined,
        k: params.k,
        candidates: params.candidates,
        max_per_document: params.max_per_document,
        escalation: params.escalation,
      },
    })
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
        className={`min-w-0 max-w-measure mx-auto w-full lg:mx-0 lg:max-w-none 2xl:order-2 ${
          asking
            ? // `self-stretch` overrides the grid's `items-start`: the column has to reach the
              // window's bottom edge for the dock to sit on it. That bottom edge exists only
              // on a wide screen, where the dialogue and its index stand side by side and
              // the column is the screen. A one-column grid below `lg` has no second row to
              // trade with, so `70dvh` there was a rectangle of nothing under the composer —
              // the dock is `fixed` on a phone and `sticky` on a desktop, and neither needs
              // the height invented for it.
              'flex w-full flex-col gap-6 self-stretch'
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
            documents={sources.documents}
            activeKeys={openKeySet}
            onSelect={(citation) => {
              const key = citationKey(citation)
              narrow({
                open: openKeys.includes(key) ? openKeys : [...openKeys, key],
                tab: key,
              })
            }}
          />
        ) : null}

        {allowed && asking ? (
          <div
            aria-hidden="true"
            className={`h-24 md:hidden ${openCitations.length > 0 ? 'hidden' : ''}`}
          />
        ) : null}

        {/* While the turn runs, the field waits at the bottom edge the follow-up question
            will use on the dialogue screen — and while the answer is coming it is a stop
            bar, not an empty form. The page does not move at the moment it navigates. */}
        {allowed && asking ? (
          <div
            className={`composer-dock fixed inset-x-0 bottom-[calc(3.5rem+1px+env(safe-area-inset-bottom))] z-10 border-t border-rule bg-paper px-4 pb-2 pt-2 md:sticky md:bottom-0 md:mt-auto md:border-0 md:px-0 md:pb-3 md:pt-3 ${
              openCitations.length > 0 ? 'max-lg:hidden' : ''
            }`}
          >
            <div className="mx-auto w-full max-w-measure">{composer}</div>
          </div>
        ) : null}
      </div>

      {openCitations.length > 0 ? (
        <PanelErrorBoundary
          title="Не удалось открыть панель источников"
          resetKey={`${activeKey ?? ''}:${openCitations.length}`}
          fallbackClassName="2xl:order-3"
        >
          <VerificationDock
            className="2xl:order-3"
            open={openCitations}
            activeKey={activeKey}
            documents={sources.documents}
            sources={sources.panelMeta}
            onActivate={(key) => narrow({ tab: key })}
            onClose={(key) => {
              const next = openKeys.filter((value) => value !== key)
              narrow({
                open: next.length > 0 ? next : undefined,
                tab: next.length > 0 ? next[next.length - 1] : undefined,
              })
            }}
            onCloseAll={() => narrow({ open: undefined, tab: undefined })}
          />
        </PanelErrorBoundary>
      ) : (
        <aside className="min-w-0 lg:sticky lg:top-20 2xl:order-3">
          <RecentDialogs />
        </aside>
      )}
    </div>
  )
}
