import { useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'

import { can, useDocuments, useLiveAsk, useMe, usePipeline, useSession } from '@/api/queries'
import { ChatMessages, LiveAnswer } from '@/components/Chat'
import { Composer } from '@/components/Composer'
import { QuestionMap } from '@/components/QuestionMap'
import { SessionHeader } from '@/components/SessionHeader'
import { Button, EmptyState, ErrorNotice } from '@/components/ui'
import { VerificationDock } from '@/components/VerificationDock'
import { SessionNotices } from '@/features/session/components/SessionNotices'
import { SessionQuestionIndex } from '@/features/session/components/SessionQuestionIndex'
import { useCitationTabs } from '@/features/session/hooks/useCitationTabs'
import { useDocumentScope } from '@/features/session/hooks/useDocumentScope'
import { useSessionScroll } from '@/features/session/hooks/useSessionScroll'
import { useSessionSources } from '@/features/session/hooks/useSessionSources'
import { useSessionTurns } from '@/features/session/hooks/useSessionTurns'
import { useFeedbackAvailability } from '@/features/session/hooks/useFeedbackAvailability'
import { useDraft } from '@/hooks/useDraft'
import { useIndexWorthIt } from '@/hooks/useIndexWorthIt'
import { usePageTitle } from '@/hooks/usePageTitle'
import { isCancelled } from '@/lib/errors'
import { KEEP_PLACE } from '@/lib/nav'

/**
 * One dialogue: the questions asked, the answer arriving, and the sources behind both.
 *
 * The route composes and stays thin on purpose. The journal and its numbering live in
 * `useSessionTurns`, the names a citation is drawn with in `useSessionSources`, the clock
 * that decides whether an index is earned in `useSessionScroll`, and the scope of the
 * question in `useDocumentScope`. What is left here is the arrangement of a conversation.
 */
export function SessionScreen() {
  const { sessionId } = useParams({ from: '/chat/$sessionId' })
  const params = useSearch({ from: '/chat/$sessionId' })
  const navigate = useNavigate()
  const me = useMe()
  const ask = useLiveAsk()
  const detail = useSession(sessionId)
  // The deeper search exists only when the built pipeline holds a second answerer: the
  // door and the knob are drawn from the deployment, not from the request shape.
  const pipeline = usePipeline()
  const canEscalate = Boolean(pipeline.data?.escalation) && can(me.data, 'ask')
  // The corpus list backs the scope picker. Citations do not read it: they carry their own
  // names, so a dialogue whose sources are on another page asks for nothing.
  const corpus = useDocuments(undefined, 200)
  const [text, setText] = useDraft(`session:${sessionId}`)
  const allowed = can(me.data, 'ask')
  const turns = useSessionTurns({ detail, live: ask.live })
  const feedback = useFeedbackAvailability(sessionId, allowed, turns.session?.started_at)
  const sources = useSessionSources({
    shown: turns.shown,
    fromLive: turns.fromLive,
    live: ask.live,
  })
  const scope = useDocumentScope({
    sessionId,
    navigate,
    docs: params.docs,
    corpus,
  })
  const {
    composerGap,
    composerRef,
    endRef,
    messagesRef,
    headerRef,
    titleGone,
    loadEarlier,
    follow,
  } = useSessionScroll({
    sessionId,
    detail,
    messageCount: turns.messages.length,
    lastSeq: turns.lastSeq,
    live: ask.live,
    allowed,
  })
  const tabs = useCitationTabs({
    sessionId,
    navigate,
    open: params.open,
    tab: params.tab,
    byKey: sources.byKey,
  })

  // A map is worth its margin only when the territory is bigger than the window: one
  // question is the question printed twice, and two are decided by whether they fit.
  const showIndex = useIndexWorthIt(turns.outline.length, messagesRef)

  // The margin has a resident only when the index or the source dock is actually visible.
  // When neither is active, the dialogue centers itself cleanly on the paper.
  const hasDock = tabs.openCitations.length > 0
  const rail = showIndex || hasDock

  // When opened with ?q=... (e.g. immediately from NewChatScreen), start asking right away.
  const [incomingQuery] = useState(() => params.q?.trim() || null)
  // StrictMode mounts, unmounts and remounts in development: without this the
  // handed-over question is asked twice, and the journal keeps both copies.
  const incomingFired = useRef(false)
  useEffect(() => {
    if (!incomingQuery || !allowed || incomingFired.current) return
    incomingFired.current = true
    // Clear q from URL search so reloads don't re-trigger the question
    void navigate({
      to: '/chat/$sessionId',
      params: { sessionId },
      search: (prev) => ({ ...prev, q: undefined }),
      ...KEEP_PLACE,
    })
    follow()
    void ask.ask({
      query: incomingQuery,
      session: sessionId,
      documentIds: scope.docs,
      k: params.k,
      candidates: params.candidates,
      maxPerDocument: params.max_per_document,
      escalation: params.escalation === 'auto' ? 'auto' : 'off',
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  /**
   * A turn that outlives the screen. A reload during an answer finds its question in the
   * journal and nothing after it: that is not a failed turn, it may still be queued, so
   * the screen joins it instead of asking again. A `404` says nothing is in flight, and
   * the notice under the question takes over.
   *
   * The attempt is remembered per question, not per screen: a dialogue reached from the
   * command palette reuses this route without remounting, and sequences restart at one in
   * every dialogue, so the wrong memory would either skip the join or repeat it forever.
   */
  const attachTried = useRef<string | null>(null)
  const attach = ask.attach
  useEffect(() => {
    if (incomingQuery || ask.pending || ask.live) return
    const tail = turns.messages.at(-1)
    if (!tail || tail.role !== 'user') return
    const key = `${sessionId}:${tail.seq}`
    if (attachTried.current === key) return
    attachTried.current = key
    // The question's own timestamp is when the wait began: the clock is the turn's, not
    // this screen's, so a reload resumes the wait where it was rather than at zero.
    const startedAt = Date.parse(tail.ts)
    void attach(sessionId, tail.text, Number.isNaN(startedAt) ? undefined : startedAt)
  }, [attach, ask.live, ask.pending, incomingQuery, sessionId, turns.messages])

  usePageTitle(turns.session?.title ?? ask.live?.query ?? incomingQuery ?? 'Диалог')

  async function submit() {
    const query = text.trim()
    if (!query || ask.pending || !allowed) return
    // Sending is a deliberate jump to the answer that is about to arrive.
    follow()
    setText('')
    try {
      await ask.ask({
        query,
        session: sessionId,
        documentIds: scope.docs,
        k: params.k,
        candidates: params.candidates,
        maxPerDocument: params.max_per_document,
        escalation: params.escalation === 'auto' ? 'auto' : 'off',
      })
    } catch {
      // The question stays available: a failure is not a delivered answer.
      setText(query)
    }
  }

  /**
   * The same question, answered deeper.
   *
   * A refusal's door and a retry after a deep pass that did not finish both come here. It
   * is one request, not a preference: the deeper search is asked for on this question, and
   * the knob keeps deciding what the next question does.
   */
  async function again(question: string) {
    const query = question.trim()
    if (!query || ask.pending || !allowed) return
    follow()
    try {
      await ask.ask({
        query,
        session: sessionId,
        documentIds: scope.docs,
        k: params.k,
        candidates: params.candidates,
        maxPerDocument: params.max_per_document,
        escalation: 'auto',
      })
    } catch {
      // Nothing to restore: the question is already in the dialogue, above the refusal.
    }
  }

  /**
   * Stopping is not a failure and not a lost question: the server closes the turn in the
   * journal, the screen keeps the preview until that record arrives, and the field stays
   * as the reader left it rather than filling itself with the question above.
   */
  function stop() {
    ask.cancel()
  }

  return (
    <div
      // A rail column is created only when there is something to show (an outline or an open
      // verification dock). Otherwise, the dialogue stays centered on the screen.
      // `md:flex-1` lets the column take the rest of the window, so the composer can rest on
      // the bottom edge instead of guessing that edge from the header's height.
      className={`grid gap-8 md:flex-1 lg:justify-center lg:gap-14 2xl:gap-12 ${
        rail
          ? showIndex && hasDock
            ? 'lg:grid-cols-[minmax(0,var(--container-measure))_20rem] xl:grid-cols-[minmax(0,var(--container-measure))_22rem] 2xl:grid-cols-[15rem_minmax(0,var(--container-measure))_20rem]'
            : 'lg:grid-cols-[minmax(0,var(--container-measure))_20rem] xl:grid-cols-[minmax(0,var(--container-measure))_22rem]'
          : 'lg:grid-cols-[minmax(0,var(--container-measure))]'
      }`}
    >
      {/* The column reaches the window's bottom edge where the composer is
          `sticky` and the dialogue stands beside its index. `self-stretch` and `flex-1`
          fill the full viewport height so the composer sits on the bottom edge without a gap. */}
      <div className="mx-auto flex w-full min-w-0 max-w-measure flex-1 flex-col gap-6 self-stretch 2xl:order-2">
        {/* One hairline between the title and the text, not two: where the phone carries a
            strip, that strip's own edge is the rule, and the header does not draw a second
            one 66 pixels above it around an empty band. */}
        <div
          ref={headerRef}
          className={`pb-4 ${showIndex ? 'lg:border-b lg:border-rule' : 'border-b border-rule'}`}
        >
          <SessionHeader
            sessionId={sessionId}
            title={turns.session?.title ?? ask.live?.query ?? incomingQuery ?? 'Диалог'}
            startedAt={turns.session?.started_at}
            canWrite={can(me.data, 'sessions:write')}
            onDeleted={() => void navigate({ to: '/' })}
          />
        </div>

        {/* The same map the wide screen keeps in its margin, in the only place a phone
            has for it. It appears on the same verdict, so neither surface is a special
            case: a dialogue of one question has no map anywhere. */}
        {showIndex ? (
          <QuestionMap
            items={turns.outline}
            title={turns.session?.title ?? 'Диалог'}
            showTitle={titleGone}
          />
        ) : null}

        <SessionNotices
          showSession={!turns.live && !incomingQuery}
          pending={detail.isPending}
          hasSessionError={detail.isError}
          sessionError={detail.error}
          onRetrySession={() => void detail.refetch()}
          hasCorpusError={corpus.isError}
          corpusError={corpus.error}
          onRetryCorpus={() => void corpus.refetch()}
        />

        {detail.data || turns.live || incomingQuery ? (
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
              className={`flex flex-col gap-6 [overflow-anchor:none] ${turns.live ? 'pb-6' : ''}`}
            >
              {/* The live turn is the dialogue while it runs: an empty journal
                  under it is not an empty dialogue, and «Диалог пуст» above the
                  question would lie. */}
              {turns.shown.length > 0 || !turns.live ? (
                <ChatMessages
                  messages={turns.shown}
                  feedback={feedback}
                  documents={sources.documents}
                  onSelect={tabs.openCitation}
                  activeKeys={tabs.openKeySet}
                  canEscalate={canEscalate}
                  onAsk={(question) => void again(question)}
                />
              ) : null}
              {turns.live ? (
                <LiveAnswer
                  turn={turns.live}
                  feedback={feedback}
                  documents={sources.documents}
                  onSelect={tabs.openCitation}
                  activeKeys={tabs.openKeySet}
                  canEscalate={canEscalate}
                  onAsk={(question) => void again(question)}
                  onRetry={() => {
                    const turn = turns.live
                    if (!turn) return
                    // The same request, not a rebuilt one: a retry after a turn that went
                    // silent must not quietly change what is being asked.
                    void ask.ask(turn.request).catch(() => undefined)
                  }}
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
            className={`md:hidden ${tabs.openCitations.length > 0 ? 'hidden' : ''}`}
            style={{ height: composerGap }}
          />
        ) : null}

        {allowed ? (
          <div
            ref={composerRef}
            className={`composer-dock fixed inset-x-0 bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-10 border-t border-rule bg-paper px-4 pb-2 pt-2 md:sticky md:bottom-0 md:mt-auto md:border-0 md:px-0 md:pb-3 md:pt-3 ${
              // The source sheet covers the lower half on a phone; an input hidden behind
              // it is still focusable and reads as a broken control, so it leaves.
              tabs.openCitations.length > 0 ? 'max-lg:hidden' : ''
            }`}
          >
            <div className="mx-auto w-full max-w-7xl">
              <Composer
                value={text}
                onChange={setText}
                onSubmit={() => void submit()}
                pending={ask.pending}
                onCancel={stop}
                placeholder="Продолжить диалог…"
                documents={scope.options}
                selected={scope.chosen}
                onAddDocument={scope.addDocument}
                scopeFull={scope.full}
                onRemoveDocument={scope.removeDocument}
              />
            </div>
          </div>
        ) : (
          <EmptyState title="Нельзя задавать вопросы">
            Вы можете читать диалог, но не задавать вопросы. Попросите администратора расширить
            доступ.
          </EmptyState>
        )}

        {/* The last answer scrolls clear of the phone composer, not under it. On a wide
            screen this anchor sits behind the dock, and the column's gap would otherwise
            leave a strip of empty paper under the field, so it takes that gap back. */}
        <div
          ref={endRef}
          className="scroll-mb-[calc(10.5rem+env(safe-area-inset-bottom))] md:-mt-6 md:scroll-mb-0"
        />
      </div>

      <SessionQuestionIndex
        visible={showIndex}
        hasDock={hasDock}
        items={turns.outline}
        title={turns.session?.title ?? 'Диалог'}
        showTitle={titleGone}
      />

      {tabs.openCitations.length > 0 ? (
        <VerificationDock
          className="2xl:order-3"
          open={tabs.openCitations}
          activeKey={tabs.activeKey}
          documents={sources.documents}
          sources={sources.panelMeta}
          onActivate={(key) =>
            void navigate({
              to: '/chat/$sessionId',
              params: { sessionId },
              search: (prev) => ({ ...prev, tab: key }),
              ...KEEP_PLACE,
            })
          }
          onClose={tabs.closeCitation}
          onCloseAll={tabs.closeDock}
        />
      ) : null}
    </div>
  )
}
