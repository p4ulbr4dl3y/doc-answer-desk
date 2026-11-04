import { useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'

import { can, useDocumentLookup, useDocuments, useLiveAsk, useMe, useSession } from '@/api/queries'
import type { LiveTurn } from '@/api/queries'
import type { Citation, SessionMessage } from '@/api/types'
import type { DocumentRef } from '@/components/Answer'
import { claimsOf, parseAnswer } from '@/lib/answer'
import { ChatMessages, LiveAnswer } from '@/components/Chat'
import { Composer } from '@/components/Composer'
import { SessionHeader } from '@/components/SessionHeader'
import { QuestionIndex } from '@/components/QuestionIndex'
import { QuestionMap } from '@/components/QuestionMap'
import { VerificationDock } from '@/components/VerificationDock'
import type { SourceMeta } from '@/components/VerificationDock'
import { RequestSettings } from '@/components/RequestSettings'
import { Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { useIndexWorthIt } from '@/hooks/useIndexWorthIt'
import { usePageTitle } from '@/hooks/usePageTitle'
import { useScrolledPast } from '@/hooks/useScrolledPast'
import { citationKey } from '@/lib/citation'
import { isCancelled } from '@/lib/errors'
import { documentName, documentOption, documentsDative, documentsLabel } from '@/lib/format'
import { isReload, KEEP_PLACE, rememberPlace, takePlace } from '@/lib/nav'
import { atEnd, followOnLoad } from '@/lib/scroll'
import type { ChatSearch } from '@/lib/search'

/**
 * While a finished turn is still on screen, the server copy of the same pair is hidden.
 *
 * The stream is invalidated into the session immediately after the last event, so the
 * refetch carries the question and the answer that `LiveAnswer` already shows. The tail
 * is matched by text, not by position: an older refetch cannot hide an unrelated pair.
 */
function withoutLivePair(messages: SessionMessage[], live: LiveTurn | null): SessionMessage[] {
  if (!live || live.phase !== 'done') return messages
  const answer = messages.at(-1)
  const question = messages.at(-2)
  if (answer?.role !== 'assistant' || question?.role !== 'user') return messages
  if (question.text !== live.query) return messages
  return messages.slice(0, -2)
}

/** Every fragment a live turn showed, so its citation numbers can open the source. */
function liveCitations(live: LiveTurn | null): Citation[] {
  if (!live) return []
  const found = live.steps.flatMap((step) => step.hits)
  return [...found, ...(live.answer?.answer.citations ?? [])]
}

export function SessionScreen() {
  const { sessionId } = useParams({ from: '/chat/$sessionId' })
  const params = useSearch({ from: '/chat/$sessionId' })
  const navigate = useNavigate()
  const me = useMe()
  const ask = useLiveAsk()
  const detail = useSession(sessionId)
  // One corpus page is enough to name most citations; the rest are looked up by id below.
  const corpus = useDocuments(undefined, 200)
  const [text, setText] = useState('')
  // The composer floats over the conversation on a phone, so the page needs exactly as
  // much room at the end as the composer covers. A fixed spacer cannot know that: a chip
  // row makes the composer taller, and the last answer would hide behind it.
  const [composerGap, setComposerGap] = useState(0)
  const endRef = useRef<HTMLDivElement | null>(null)
  /** The turns themselves, measured to decide whether the index is earned. */
  const messagesRef = useRef<HTMLDivElement | null>(null)
  const composerRef = useRef<HTMLDivElement | null>(null)
  const lastClosed = useRef<string | null>(null)
  const openCount = useRef(0)
  // Follow the answer only while the reader is already at the end. Scrolling up to
  // reread an earlier turn must not be undone by the next streamed token. `null` means the
  // question has not been answered yet: the place is the reader's until the dialogue
  // arrives — a reload restores them to where they were, and that place is not the end.
  const stick = useRef<boolean | null>(null)
  /** The page height before older messages were asked for, so the insert below is still. */
  const earlier = useRef<{ height: number; pages: number } | null>(null)
  /** The place a reload is owed, taken from the tab and spent before the first paint. */
  const place = useRef<number | null>(null)
  /** Which dialogue has already chosen whether its reader follows the end. */
  const decidedFor = useRef<string | null>(null)

  const pages = detail.data?.pages
  const messages = useMemo(
    () => (pages ? [...pages].reverse().flatMap((page) => page.messages) : []),
    [pages],
  )
  const session = pages?.[0]?.session
  const lastSeq = messages.at(-1)?.seq
  // The live turn takes the tail's place until the next question; see `withoutLivePair`.
  const live = ask.live
  const shown = useMemo(() => withoutLivePair(messages, live), [messages, live])
  const fromLive = useMemo(() => liveCitations(live), [live])

  // The dialogue's own index. A long session is a stack of questions, and the only way
  // back to one of them was to scroll. Empty space beside the measure earns its keep
  // better as a table of contents than as margin.
  //
  // The numbering comes from the dialogue, not from the page: `questions_before` on the
  // oldest loaded page says how many questions the dialogue asked before this window, so a
  // question keeps its number whether one page is loaded or four.
  const questionsBefore = pages?.at(-1)?.questions_before ?? 0
  const outline = useMemo(
    () =>
      shown
        .filter((message) => message.role === 'user')
        .map((message, index) => ({
          seq: message.seq,
          text: message.text,
          number: questionsBefore + index + 1,
        })),
    [shown, questionsBefore],
  )

  // The dialogue, not the open tabs: a citation that exists is one the reader can open,
  // whether or not it is open now. The live turn counts too — a dock that cannot be opened
  // until the page is reloaded would be no dock at all.
  const citationsPresent =
    shown.some((message) => message.role === 'assistant' && message.citations.length > 0) ||
    (live?.answer?.answer?.citations.length ?? 0) > 0

  // A map is worth its margin only when the territory is bigger than the window: one
  // question is the question printed twice, and two are decided by whether they fit.
  const showIndex = useIndexWorthIt(outline.length, messagesRef)

  // The title and its block, so a strip of chrome can tell whether it still has to name
  // the dialogue. A phone has no margin to keep the index in, and a 6000-pixel column
  // printed its name exactly once — at the top, where nobody reading is.
  const headerRef = useRef<HTMLDivElement>(null)
  const titleGone = useScrolledPast(headerRef)

  // Whether the right margin has a resident. It holds the index or the source sheet, and
  // the sheet is what a citation opens — so a dialogue without a single citation (a
  // refusal, say) can never open anything there. Reserving it anyway left the answer
  // column 190px off centre beside 350px of paper that nothing could ever occupy.
  const rail = showIndex || citationsPresent

  // Names and page counts together: a citation to a one-page document must not print
  // "стр. 1", and the answer does not fetch the document to find that out.
  const known = useMemo(() => {
    const refs = new Map<string, { title: string; pages: number }>()
    for (const document of corpus.data?.documents ?? []) {
      refs.set(document.document_id, {
        // The document screen names a page by the heading the OCR read; a citation tab
        // that used the upload's file name instead would look like another document.
        title: document.heading?.trim() || documentName(document),
        pages: document.page_to - document.page_from + 1,
      })
    }
    return refs
  }, [corpus.data?.documents])
  // A citation stores an id, not a name. Documents outside the loaded corpus page are
  // looked up once each: an empty window is the honest "removed or reindexed" answer.
  const unknown = useMemo(() => {
    // Wait for the corpus page: otherwise every citation is "unknown" for one render and
    // a long dialogue fires a request per document before the names arrive.
    if (corpus.isPending) return []
    const ids = new Set<string>()
    for (const message of shown) {
      for (const citation of message.citations) {
        if (!known.has(citation.document_id)) ids.add(citation.document_id)
      }
    }
    for (const citation of fromLive) {
      if (!known.has(citation.document_id)) ids.add(citation.document_id)
    }
    return [...ids]
  }, [shown, fromLive, known, corpus.isPending])
  const lookups = useDocumentLookup(unknown)
  const documents = useMemo(() => {
    const refs = new Map<string, DocumentRef>()
    for (const [documentId, ref] of known) {
      refs.set(documentId, { title: ref.title, missing: false, pages: ref.pages })
    }
    unknown.forEach((documentId, index) => {
      const data = lookups[index]?.data
      if (!data) {
        refs.set(documentId, { title: null, missing: false })
      } else if (data.page_count === 0) {
        refs.set(documentId, { title: null, missing: true })
      } else {
        refs.set(documentId, {
          title: data.heading?.trim() || documentName(data),
          missing: false,
          pages: data.page_count,
        })
      }
    })
    return refs
  }, [known, unknown, lookups])

  const allowed = can(me.data, 'ask')
  usePageTitle(session?.title ?? 'Диалог')

  // The composer is fixed above the tab bar; `main` already reserves part of that space,
  // so the spacer covers the rest and follows the composer when it grows.
  useLayoutEffect(() => {
    const node = composerRef.current
    if (!node) return
    const main = node.closest('main')
    const measure = () => {
      // Hidden behind an open source on a phone: keep the last gap for when it returns.
      if (node.getBoundingClientRect().height === 0) return
      const reserved = main ? Number.parseFloat(getComputedStyle(main).paddingBottom) || 0 : 0
      const covered = window.innerHeight - node.getBoundingClientRect().top
      setComposerGap(Math.max(0, Math.round(covered - reserved)))
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    window.addEventListener('resize', measure)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', measure)
    }
  }, [allowed])

  // Tabs are links: the same dialogue can be reopened with both sources on screen.
  const byKey = useMemo(() => {
    const map = new Map<string, Citation>()
    for (const message of shown) {
      for (const citation of message.citations) map.set(citationKey(citation), citation)
    }
    for (const citation of fromLive) map.set(citationKey(citation), citation)
    return map
  }, [shown, fromLive])
  // The number the answer printed (`[1]`), the question that found the fragment and the
  // sentence that cited it: the panel says which source this is in the numbering on
  // screen, and shows the claim the fragment has to answer. Numbering is the answer's own
  // list, so it matches the sources below the answer even when several answers are open.
  const sourceMeta = useMemo(() => {
    const meta = new Map<string, SourceMeta>()
    const number = (citations: readonly Citation[], question: string, text: string) => {
      const claims = claimsOf(parseAnswer(text, citations))
      citations.forEach((citation, index) => {
        const claim = claims.get(index + 1)
        meta.set(
          citationKey(citation),
          claim ? { number: index + 1, question, claim } : { number: index + 1, question },
        )
      })
    }
    let question = ''
    for (const message of shown) {
      if (message.role === 'user') {
        question = message.text
        continue
      }
      number(message.citations, question, message.text)
    }
    // Hits a live turn showed but its answer did not cite have no number in the answer:
    // they are still readable, and the panel says only what it knows.
    return meta
  }, [shown])

  // The same, for the turn still arriving: it is one message, so it is cheap to redo on
  // every token, and the settled log above is not walked again for it.
  const liveMeta = useMemo(() => {
    const meta = new Map<string, SourceMeta>()
    const answer = live?.answer?.answer
    if (!answer) return meta
    const claims = claimsOf(parseAnswer(answer.text, answer.citations))
    answer.citations.forEach((citation, index) => {
      const claim = claims.get(index + 1)
      const question = live?.query ?? ''
      meta.set(
        citationKey(citation),
        claim ? { number: index + 1, question, claim } : { number: index + 1, question },
      )
    })
    return meta
  }, [live?.answer?.answer, live?.query])

  const panelMeta = useMemo(() => new Map([...sourceMeta, ...liveMeta]), [sourceMeta, liveMeta])

  // A hand-edited link can spell `open` as a single string; only the list form opens tabs.
  const openKeys = Array.isArray(params.open) ? params.open : []
  // The list below each answer marks the rows the panel is showing: the panel counts from
  // the answer, and the list has to agree with it without the reader counting.
  const openKeySet = useMemo(
    () => new Set(Array.isArray(params.open) ? params.open : []),
    [params.open],
  )
  const openCitations = openKeys
    .map((key) => byKey.get(key))
    .filter((citation): citation is Citation => citation !== undefined)
  const activeKey = openCitations.some((citation) => citationKey(citation) === params.tab)
    ? (params.tab ?? null)
    : openCitations.length > 0
      ? citationKey(openCitations[openCitations.length - 1]!)
      : null

  // Closing the last tab returns the reader to the source they came from.
  useEffect(() => {
    if (openCitations.length > 0) {
      openCount.current = openCitations.length
      return
    }
    if (openCount.current > 0 && lastClosed.current) {
      const selector = `[data-citation-key="${lastClosed.current}"]`
      document.querySelector<HTMLElement>(selector)?.focus()
      openCount.current = 0
    }
  }, [openCitations.length])

  function openCitation(citation: Citation) {
    const key = citationKey(citation)
    const open = openKeys.includes(key) ? openKeys : [...openKeys, key]
    lastClosed.current = key
    void navigate({
      to: '/chat/$sessionId',
      params: { sessionId },
      search: (prev) => ({ ...prev, open, tab: key }),
      ...KEEP_PLACE,
    })
  }

  function closeCitation(key: string) {
    const open = openKeys.filter((value) => value !== key)
    lastClosed.current = key
    void navigate({
      to: '/chat/$sessionId',
      params: { sessionId },
      search: (prev) => ({
        ...prev,
        open: open.length > 0 ? open : undefined,
        tab: open.length > 0 ? open[open.length - 1] : undefined,
      }),
      ...KEEP_PLACE,
    })
  }

  function closeDock() {
    if (activeKey) lastClosed.current = activeKey
    void navigate({
      to: '/chat/$sessionId',
      params: { sessionId },
      search: (prev) => ({ ...prev, open: undefined, tab: undefined }),
      ...KEEP_PLACE,
    })
  }

  const docs = params.docs ?? []
  // One mapping for every document row: the picker, the chips and the index all name a
  // document the same way (`lib/format`).
  const options = useMemo(
    () => (corpus.data?.documents ?? []).map(documentOption),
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

  // "Near the end" is measured from the last pixel of the page, so a tall answer still
  // counts as being read to the end, and a reader who scrolled up is left alone.
  useEffect(() => {
    const root = document.documentElement
    function follow() {
      stick.current = atEnd(window.scrollY, root.scrollHeight, window.innerHeight)
    }
    window.addEventListener('scroll', follow, { passive: true })
    return () => window.removeEventListener('scroll', follow)
  }, [])

  // A new dialogue asks the question again: its place is decided when it arrives. A reload
  // asks for the paragraph the reader was in, and takes it back once the page has arrived —
  // this router owns the window, so the browser restores the top, not the place.
  useEffect(() => {
    // One decision per dialogue. An effect that runs twice — the strict mode of development
    // does exactly that — must not spend the place and then forget it.
    if (decidedFor.current === sessionId) return
    decidedFor.current = sessionId
    stick.current = null
    place.current = null
    const restored = isReload(
      typeof performance !== 'undefined'
        ? (performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined)
            ?.type
        : undefined,
    )
      ? takePlace(window.sessionStorage, sessionId)
      : null
    if (restored !== null) {
      place.current = restored
      stick.current = false
    }
  }, [sessionId])

  // The place is taken before paint, so the reader never sees the top of the dialogue they
  // are not at.
  useLayoutEffect(() => {
    if (place.current === null || messages.length === 0) return
    window.scrollTo(0, place.current)
    place.current = null
  }, [messages.length])

  // Written on the way out: a reload is the only reader of it.
  useEffect(() => {
    function keep() {
      rememberPlace(window.sessionStorage, { sessionId, y: Math.round(window.scrollY) })
    }
    window.addEventListener('pagehide', keep)
    return () => window.removeEventListener('pagehide', keep)
  }, [sessionId])

  // Decided once, on the first page, and before the effect that would scroll: a reload
  // restores the reader to the middle of a long dialogue, and the answer landing after it
  // must not pull them off the place they chose.
  useEffect(() => {
    if (stick.current !== null || messages.length === 0) return
    const root = document.documentElement
    stick.current = followOnLoad(window.scrollY, root.scrollHeight, window.innerHeight)
  }, [messages.length])

  // An older page is inserted above the reader. The browser's own anchoring would hold the
  // place on Chrome and does nothing on Safari, and a page that has `overflow-anchor: none`
  // anywhere above loses it too — so the shift is ours: measure the page, and give back
  // exactly the height that arrived.
  useLayoutEffect(() => {
    const before = earlier.current
    if (!before) return
    const pages = detail.data?.pages.length ?? 0
    if (pages === before.pages) return
    earlier.current = null
    const grown = document.documentElement.scrollHeight - before.height
    if (grown > 0) window.scrollBy(0, grown)
  }, [detail.data?.pages.length])

  useEffect(() => {
    if (detail.isError) earlier.current = null
  }, [detail.isError])

  // Follow new answers. Loading older pages does not change the last seq, so the reader
  // stays where they were instead of being thrown to the bottom.
  useEffect(() => {
    if (stick.current !== true) return
    // A link to a question asks for that question, not for the end of the dialogue; the
    // index writes these links, so they have to survive the page that writes them.
    if (/^#turn-\d+$/.test(window.location.hash)) return
    endRef.current?.scrollIntoView({ block: 'nearest' })
  }, [lastSeq, live?.text.length, live?.steps.length])

  /** Older messages arrive above the reader: the handler records the height they land on. */
  function loadEarlier() {
    if (earlier.current) return
    earlier.current = {
      height: document.documentElement.scrollHeight,
      pages: detail.data?.pages.length ?? 0,
    }
    void detail.fetchNextPage()
  }

  async function submit() {
    const query = text.trim()
    if (!query || ask.pending || !allowed) return
    // Sending is a deliberate jump to the answer that is about to arrive.
    stick.current = true
    setText('')
    try {
      await ask.ask({
        query,
        session: sessionId,
        documentIds: strict ? docs : [],
        k: params.k,
        candidates: params.candidates,
        maxPerDocument: params.max_per_document,
      })
    } catch {
      // The question stays available: a failure is not a delivered answer.
      setText(query)
    }
  }

  /** Stopping is not a failure: the live turn goes away and the question comes back. */
  function stop() {
    const query = ask.live?.query
    ask.cancel()
    if (query && !text.trim()) setText(query)
  }

  return (
    <div
      // The rail is reserved whether or not it has anything in it: a column that appears
      // with the first question and widens when sources open moves the text the reader is
      // in the middle of reading.
      // `md:flex-1` lets the column take the rest of the window, so the composer can rest on
      // the bottom edge instead of guessing that edge from the header's height.
      className={`grid gap-8 md:flex-1 lg:justify-center lg:gap-14 2xl:gap-12 ${
        rail
          ? 'lg:grid-cols-[minmax(0,var(--container-measure))_20rem] xl:grid-cols-[minmax(0,var(--container-measure))_22rem] 2xl:grid-cols-[15rem_minmax(0,var(--container-measure))_20rem]'
          : 'lg:grid-cols-[minmax(0,var(--container-measure))]'
      }`}
    >
      <div className="mx-auto flex min-h-[70dvh] w-full min-w-0 max-w-measure flex-col gap-6 2xl:order-2">
        {/* One hairline between the title and the text, not two: where the phone carries a
            strip, that strip's own edge is the rule, and the header does not draw a second
            one 66 pixels above it around an empty band. */}
        <div
          ref={headerRef}
          className={`pb-4 ${showIndex ? 'lg:border-b lg:border-rule' : 'border-b border-rule'}`}
        >
          <SessionHeader
            sessionId={sessionId}
            title={session?.title ?? 'Диалог'}
            startedAt={session?.started_at}
            canWrite={can(me.data, 'sessions:write')}
            onDeleted={() => void navigate({ to: '/' })}
          />
        </div>

        {/* The same map the wide screen keeps in its margin, in the only place a phone
            has for it. It appears on the same verdict, so neither surface is a special
            case: a dialogue of one question has no map anywhere. */}
        {showIndex ? (
          <QuestionMap items={outline} title={session?.title ?? 'Диалог'} showTitle={titleGone} />
        ) : null}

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
                  onClick={loadEarlier}
                  disabled={detail.isFetchingNextPage}
                >
                  {detail.isFetchingNextPage ? 'Загружаю…' : 'Более ранние сообщения'}
                </Button>
              </div>
            ) : null}
            {/* The turns are one measurable thing; the anchor and the pager below are
                screen furniture, not dialogue, and must not lend it height. The bottom
                padding is the room the stage line needs: it is the last thing on screen
                while the answer is still being searched for, and it must not sit on the
                dock's edge. */}
            <div
              ref={messagesRef}
              className={`flex flex-col gap-6 [overflow-anchor:none] ${live ? 'pb-6' : ''}`}
            >
              <ChatMessages
                messages={shown}
                documents={documents}
                onSelect={openCitation}
                activeKeys={openKeySet}
              />
              {live ? (
                <LiveAnswer
                  turn={live}
                  documents={documents}
                  onSelect={openCitation}
                  activeKeys={openKeySet}
                />
              ) : null}
            </div>
          </>
        ) : null}

        {ask.error && !isCancelled(ask.error) ? (
          <ErrorNotice error={ask.error} title="Вопрос не выполнен" />
        ) : null}

        {/* The composer is pinned above the tab bar on a phone; the spacer lets the last
            answer scroll clear of it. On a wide screen it is pinned to the bottom edge the
            same way: reading back through a long answer must not put the field out of reach,
            and scrolling down to type is a tax on every follow-up question. */}
        {allowed ? (
          <div
            aria-hidden="true"
            className={`md:hidden ${openCitations.length > 0 ? 'hidden' : ''}`}
            style={{ height: composerGap }}
          />
        ) : null}

        {allowed ? (
          <div
            ref={composerRef}
            className={`composer-dock fixed inset-x-0 bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-10 border-t border-rule bg-paper px-4 pb-2 pt-2 md:sticky md:bottom-0 md:mt-auto md:border-0 md:px-0 md:pb-3 md:pt-3 ${
              // The source sheet covers the lower half on a phone; an input hidden behind
              // it is still focusable and reads as a broken control, so it leaves.
              openCitations.length > 0 ? 'max-lg:hidden' : ''
            }`}
          >
            <div className="mx-auto w-full max-w-7xl">
              {docs.length > 0 ? (
                <p className="mb-1 px-1 text-caption text-ink-soft">
                  {strict
                    ? `Вопрос только по ${documentsDative(docs.length)}.`
                    : `Выбрано: ${documentsLabel(docs.length)}, но вопрос идёт по всем документам.`}
                </p>
              ) : null}
              <Composer
                value={text}
                onChange={setText}
                onSubmit={() => void submit()}
                pending={ask.pending}
                onCancel={stop}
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
              Вы можете читать диалог, но не задавать вопросы. Попросите администратора расширить
              доступ.
            </EmptyState>
          </Card>
        )}

        {/* The last answer scrolls clear of the phone composer, not under it. On a wide
            screen this anchor sits behind the dock, and the column's gap would otherwise
            leave a strip of empty paper under the field, so it takes that gap back. */}
        <div
          ref={endRef}
          className="scroll-mb-[calc(10.5rem+env(safe-area-inset-bottom))] md:-mt-6 md:scroll-mb-0"
        />
      </div>

      {/* The index stays on the left once there is room for two margins, and holding it
          there is what keeps the two side columns from trading places when a source
          opens: the text never moves, only the right margin changes its content. */}
      <aside
        className={
          openCitations.length === 0
            ? 'hidden lg:block 2xl:order-1'
            : 'hidden 2xl:order-1 2xl:block'
        }
      >
        {showIndex ? (
          <QuestionIndex items={outline} title={session?.title ?? 'Диалог'} showTitle={titleGone} />
        ) : null}
      </aside>

      {openCitations.length > 0 ? (
        <VerificationDock
          className="2xl:order-3"
          open={openCitations}
          activeKey={activeKey}
          documents={documents}
          sources={panelMeta}
          onActivate={(key) =>
            void navigate({
              to: '/chat/$sessionId',
              params: { sessionId },
              search: (prev) => ({ ...prev, tab: key }),
              ...KEEP_PLACE,
            })
          }
          onClose={closeCitation}
          onCloseAll={closeDock}
        />
      ) : null}
    </div>
  )
}
