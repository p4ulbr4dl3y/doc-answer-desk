import type { LiveTurn } from '@/api/queries'
import type { Citation, SessionMessage } from '@/api/types'

import { Answer } from './Answer'
import type { DocumentRef } from './Answer'
import { LiveSteps } from './LiveSteps'
import { EmptyState } from './ui'

/**
 * A question is a filed index card: ink on paper, aligned to the reader's own margin and
 * to the same measure the answer keeps, so the dialogue has one right edge, not three.
 */
function Question({ text }: { text: string }) {
  return (
    <div className="ml-auto w-fit max-w-full rounded-panel bg-ink px-3.5 py-2.5">
      <p className="wrap-anywhere whitespace-pre-wrap font-serif text-read leading-6 text-sheet">
        {text}
      </p>
    </div>
  )
}

export function ChatMessages({
  messages,
  documents,
  onSelect,
  activeKeys,
}: {
  messages: SessionMessage[]
  documents: Map<string, DocumentRef>
  onSelect: (citation: Citation) => void
  activeKeys?: ReadonlySet<string>
}) {
  if (messages.length === 0) {
    return <EmptyState title="Диалог пуст">Задайте первый вопрос в поле ниже.</EmptyState>
  }
  return (
    // Not a live region: the turn that arrives while the reader waits is announced by
    // `LiveAnswer`, and re-reading the whole log on every refetch only adds noise.
    <ol className="space-y-8">
      {messages.map((message) => (
        <li key={message.seq} id={`turn-${message.seq}`} className="scroll-mt-[6.5rem]">
          {message.role === 'user' ? (
            <Question text={message.text} />
          ) : (
            <>
              <Answer
                text={message.text}
                citations={message.citations}
                ts={message.ts}
                documents={documents}
                onSelect={onSelect}
                activeKeys={activeKeys}
              />
            </>
          )}
        </li>
      ))}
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
}: {
  turn: LiveTurn
  documents: Map<string, DocumentRef>
  onSelect: (citation: Citation) => void
  activeKeys?: ReadonlySet<string>
}) {
  const answer = turn.answer?.answer
  const text = answer?.text ?? turn.text
  return (
    <div className="space-y-3">
      <Question text={turn.query} />
      {/* The first words end the search: after that the answer itself is the progress,
          and a second "Ищу в документах…" would contradict the text under it. */}
      {turn.phase === 'streaming' && !text ? (
        <LiveSteps steps={turn.steps} phase={turn.phase} startedAt={turn.startedAt} />
      ) : null}
      {text ? (
        <Answer
          text={text}
          citations={answer?.citations ?? []}
          documents={documents}
          onSelect={onSelect}
          activeKeys={activeKeys}
          truncated={answer?.truncated}
          refused={answer?.refused ?? undefined}
        />
      ) : null}
      {/* One quiet announcement instead of streaming every token through a live region. */}
      <p role="status" className="sr-only">
        {turn.phase === 'done' ? 'Ответ готов.' : ''}
      </p>
    </div>
  )
}
