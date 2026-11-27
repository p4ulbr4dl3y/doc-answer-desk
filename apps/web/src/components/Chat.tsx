import { useState } from 'react'

import type { LiveTurn } from '@/api/queries'
import type { Citation, EscalationInfo, SessionMessage } from '@/api/types'
import { refusalFold } from '@/lib/escalation'

import { Answer } from './Answer'
import { Feedback } from './Feedback'
import type { DocumentRef } from './Answer'
import { LiveSteps } from './LiveSteps'
import { PanelErrorBoundary } from './PanelErrorBoundary'
import { TurnNotice } from './TurnNotice'
import { Button, EmptyState } from './ui'

/**
 * A question is set on the column's own x, not in a bubble: the dialogue is one text read
 * top to bottom, and the question is marked by the rule in the margin, not by a surface of
 * its own (ADR-0038).
 */
function Question({ text }: { text: string }) {
  return (
    <div className="py-0.5">
      <p className="wrap-anywhere whitespace-pre-wrap font-serif text-read font-medium text-ink">
        {text}
      </p>
    </div>
  )
}

/**
 * Ask one question again, deeper.
 *
 * A refusal's door and a deep pass's retry both end here: the reader wants the same
 * question answered by the same pipeline, and the only thing that differs is the label on
 * the button they pressed. The turn keeps its place in the dialogue, so the question is
 * minted once and reused rather than retyped.
 */
export type AskAgain = (question: string) => void

/**
 * The refusal the deeper answerer was given, folded above the answer it produced.
 *
 * Both passes write into one record, so a refusal printed as part of the answer reads as an
 * answer arguing with its own first sentence. The words come from the stream while the turn
 * runs and from the journal's answer after a reload - the replay hands the hand-off step
 * over before any text, so there is nothing to fold from the preview there. The answer's
 * text itself already says the refusal when the deep pass produced nothing, and then the
 * fold is skipped (see `refusalFold`).
 */
function FirstRefusal({
  text,
  streamed,
  escalation,
}: {
  text: string
  /** What the live pass folded when its hand-off arrived, if this screen watched it. */
  streamed?: string
  escalation?: EscalationInfo | null
}) {
  const fold = refusalFold(text, streamed, escalation?.first_refusal)
  if (!fold) return null
  return <p className="mb-3 text-small leading-5 text-ink-soft">{fold}</p>
}

/**
 * An answer belongs to the question above it, and the door in a refusal answers *that*
 * question. The pair is read from the list itself, so no call site has to keep a cursor
 * and a render never mutates anything to find the question a turn belongs to.
 */
function questionBefore(messages: readonly SessionMessage[], index: number): string {
  const reference = messages[index]?.question_seq
  if (reference != null) {
    // The referenced question may be on an unloaded page. Never substitute a different
    // question: the retry would silently run a different turn after concurrent requests.
    return (
      messages.find((message) => message.seq === reference && message.role === 'user')?.text ?? ''
    )
  }
  // Older journals have no identity; preserve their historical sequential behaviour.
  for (let at = index - 1; at >= 0; at -= 1) {
    const one = messages[at]
    if (one?.role === 'user') return one.text
  }
  return ''
}

export function ChatMessages({
  messages,
  documents,
  onSelect,
  activeKeys,
  canEscalate = false,
  onAsk,
  onClarify,
  onExample,
  feedback,
}: {
  messages: SessionMessage[]
  feedback?: { sessionId: string; startedAt: string }
  documents: Map<string, DocumentRef>
  onSelect: (citation: Citation) => void
  activeKeys?: ReadonlySet<string>
  /** The pipeline holds a second answerer, so a refused turn can offer it. */
  canEscalate?: boolean
  onAsk?: AskAgain
  /** Follow-up click on a clarifying choice chip (runs as a regular turn, not forced escalation). */
  onClarify?: (option: string) => void
  /** Fill the composer with an example question from the empty dialogue. */
  onExample?: () => void
}) {
  if (messages.length === 0) {
    return (
      <EmptyState
        title="Диалог пуст"
        action={
          onExample ? (
            <Button variant="secondary" size="sm" onClick={onExample}>
              Вставить пример
            </Button>
          ) : undefined
        }
      >
        Задайте первый вопрос в поле ниже.
      </EmptyState>
    )
  }
  return (
    // Not a live region: the turn that arrives while the reader waits is announced by
    // `LiveAnswer`, and re-reading the whole log on every refetch only adds noise.
    <ol>
      {messages.map((message, index) => {
        const question = questionBefore(messages, index)
        // The journal closes a turn that produced no answer with the code that ended it,
        // and a question with nothing after it is a turn an older build left open. Both
        // read the same way: what happened, and how to ask again.
        const failure = message.role === 'assistant' ? message.attrs?.error : undefined
        const unanswered = message.role === 'user' && index === messages.length - 1
        const next = messages[index + 1]
        // A question and its reply share one turn (`mb-3`, matching `LiveAnswer` and
        // `unanswered`), while separate turns keep `mb-8` so settling never shifts the notice.
        const spacing =
          index === messages.length - 1
            ? ''
            : message.role === 'user' && next?.role === 'assistant'
              ? 'mb-3'
              : 'mb-8'
        return (
          <li
            key={message.seq}
            id={`turn-${message.seq}`}
            className={spacing ? `scroll-mt-[6.5rem] ${spacing}` : 'scroll-mt-[6.5rem]'}
          >
            {message.role === 'user' ? (
              <>
                <Question text={message.text} />
                {unanswered ? (
                  <div className="mt-3">
                    <TurnNotice onRetry={onAsk ? () => onAsk(message.text) : undefined} />
                  </div>
                ) : null}
              </>
            ) : failure ? (
              <TurnNotice
                code={failure}
                onRetry={onAsk && question ? () => onAsk(question) : undefined}
              />
            ) : (
              <>
                <FirstRefusal text={message.text} escalation={message.escalation} />
                <PanelErrorBoundary title="Не удалось отобразить ответ" resetKey={message.seq}>
                  <Answer
                    text={message.text}
                    body={message.body ?? []}
                    citations={message.citations ?? []}
                    ts={message.ts}
                    documents={documents}
                    onSelect={onSelect}
                    activeKeys={activeKeys}
                    refused={message.refused ?? undefined}
                    fragmentsCut={message.fragments_cut ?? false}
                    escalation={message.escalation}
                    canEscalate={canEscalate && question.length > 0}
                    onEscalate={onAsk && question ? () => onAsk(question) : undefined}
                    onRetry={onAsk && question ? () => onAsk(question) : undefined}
                    decision={message.decision ?? ''}
                    clarifyOptions={message.clarify_options ?? []}
                    onSelectOption={
                      index === messages.length - 1 ? (onClarify ?? onAsk) : undefined
                    }
                    ticketId={message.ticket_id ?? ''}
                    ticketNumber={message.ticket_number ?? ''}
                    ticketEmailTo={message.ticket_email_to ?? ''}
                    ticketEmailSubject={message.ticket_email_subject ?? ''}
                  />
                </PanelErrorBoundary>
                {feedback && message.question_seq != null && !message.attrs?.error ? (
                  <Feedback
                    sessionId={feedback.sessionId}
                    sessionStartedAt={feedback.startedAt}
                    answerSeq={message.seq}
                  />
                ) : null}
              </>
            )}
          </li>
        )
      })}
    </ol>
  )
}

/**
 * The turn that is still arriving. It is not a session message yet, but the reader needs
 * the question, the moves and the text in the same place they will later find the answer.
 */
export function LiveAnswer({
  turn,
  documents,
  onSelect,
  activeKeys,
  canEscalate = false,
  onAsk,
  onClarify,
  onRetry,
  feedback,
}: {
  turn: LiveTurn
  feedback?: { sessionId: string; startedAt: string }
  documents: Map<string, DocumentRef>
  onSelect: (citation: Citation) => void
  activeKeys?: ReadonlySet<string>
  canEscalate?: boolean
  onAsk?: AskAgain
  onClarify?: (option: string) => void
  /** The same request once more, after a turn that stopped talking. */
  onRetry?: () => void
}) {
  const stopped = turn.phase === 'stopped'
  const answer = turn.answer?.answer
  const text = stopped ? '' : (answer?.text ?? turn.text)
  const refused = answer?.refused ?? undefined
  const deep = answer?.escalation ?? null
  // The stage of a turn is announced when it changes, and the answer when it arrives: one
  // live region for the turn, never a second one narrating frames. `LiveSteps` feeds it.
  const [stage, setStage] = useState('')
  // A joined turn has no request to repeat - the journal keeps the question, not its `k`,
  // documents and escalation - so a rebuilt retry would answer `409` while the turn it
  // meant to nudge still runs, and the join would never come back. The button is not
  // offered at all: nothing is lost, the answer is still on its way.
  const retry =
    turn.request === null ? undefined : (onRetry ?? (onAsk ? () => onAsk(turn.query) : undefined))
  return (
    <div>
      <div className="space-y-3">
        <Question text={turn.query} />
        {/* The refusal is still on screen while the second pass runs: it is what the deeper
            answerer was given, and a turn that hid it would look like a new question. */}
        {!stopped ? (
          <FirstRefusal text={text} streamed={turn.firstRefusal} escalation={deep} />
        ) : null}
        {/* The first words end the search: after that the answer itself is the progress,
            and a second "Ищу в документах…" would contradict the text under it. */}
        {turn.phase === 'streaming' && !text ? (
          <LiveSteps
            steps={turn.steps}
            phase={turn.phase}
            startedAt={turn.startedAt}
            lastEventAt={turn.lastEventAt}
            deepStartedAt={turn.deep?.startedAt ?? null}
            onAnnounce={setStage}
            onRetry={retry}
          />
        ) : null}
        {text ? (
          <PanelErrorBoundary title="Не удалось отобразить ответ" resetKey={turn.query}>
            <Answer
              text={text}
              // The answer that arrived is laid out by the server (ADR-0078); only the words still
              // streaming have no layout yet. Re-parsing the log after the answer landed would
              // read the same turn two ways: once live, once again after a reload.
              body={answer?.body ?? []}
              citations={answer?.citations ?? []}
              documents={documents}
              onSelect={onSelect}
              activeKeys={activeKeys}
              refused={refused}
              fragmentsCut={answer?.fragments_cut ?? false}
              escalation={deep}
              canEscalate={canEscalate}
              onEscalate={onAsk ? () => onAsk(turn.query) : undefined}
              onRetry={retry}
              decision={answer?.decision ?? ''}
              clarifyOptions={answer?.clarify_options ?? []}
              onSelectOption={onClarify ?? onAsk}
              ticketId={answer?.ticket_id ?? ''}
              ticketNumber={answer?.ticket_number ?? ''}
              ticketEmailTo={answer?.ticket_email_to ?? ''}
              ticketEmailSubject={answer?.ticket_email_subject ?? ''}
            />
          </PanelErrorBoundary>
        ) : null}
        {/* A stop is immediate: the journal record that replaces this preview is written by
            the server after the disconnect, and the reader must not watch a dead turn while
            it travels. */}
        {stopped ? <TurnNotice code="Cancelled" /> : null}
        {feedback &&
        turn.phase === 'done' &&
        turn.answer &&
        turn.messageSeq > 0 &&
        turn.questionSeq > 0 ? (
          <Feedback
            sessionId={feedback.sessionId}
            sessionStartedAt={feedback.startedAt}
            answerSeq={turn.messageSeq}
          />
        ) : null}
      </div>
      {/* Kept outside `space-y-3` so `:not(:last-child)` does not add a phantom bottom
          margin under the last visible turn block. */}
      <p role="status" className="sr-only">
        {turn.phase === 'done' ? 'Ответ готов.' : turn.phase === 'streaming' ? stage : ''}
      </p>
    </div>
  )
}
