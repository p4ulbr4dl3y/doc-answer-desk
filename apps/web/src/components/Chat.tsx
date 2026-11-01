import type { LiveTurn } from '@/api/queries'
import type { Citation, SessionMessage } from '@/api/types'

import { Answer } from './Answer'
import type { DocumentRef } from './Answer'
import { asStepView, storedSteps } from '@/lib/steps'

import { LiveSteps } from './LiveSteps'
import { EmptyState } from './ui'

/** A question is a filed index card: ink on paper, aligned to the reader's own margin. */
function Question({ text }: { text: string }) {
  return (
    <div className="ml-auto w-fit max-w-2xl rounded-panel bg-ink px-3.5 py-2.5">
      <p className="whitespace-pre-wrap font-serif text-[15.5px] leading-6 text-sheet">{text}</p>
    </div>
  )
}

export function ChatMessages({
  messages,
  documents,
  onSelect,
}: {
  messages: SessionMessage[]
  documents: Map<string, DocumentRef>
  onSelect: (citation: Citation) => void
}) {
  if (messages.length === 0) {
    return <EmptyState title="Диалог пуст">Задайте первый вопрос в поле ниже.</EmptyState>
  }
  return (
    // A screen reader hears a new answer when it arrives; the list is a log, not a table.
    <ol className="space-y-8" aria-live="polite" aria-relevant="additions text">
      {messages.map((message) => (
        <li key={message.seq}>
          {message.role === 'user' ? (
            <Question text={message.text} />
          ) : (
            <>
              {message.steps?.length > 0 ? (
                <LiveSteps steps={storedSteps(message.steps)} onSelect={onSelect} pending={false} />
              ) : null}
              <Answer
                text={message.text}
                citations={message.citations}
                ts={message.ts}
                documents={documents}
                onSelect={onSelect}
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
}: {
  turn: LiveTurn
  documents: Map<string, DocumentRef>
  onSelect: (citation: Citation) => void
}) {
  const answer = turn.answer?.answer
  const text = answer?.text ?? turn.text
  return (
    <div className="space-y-3" aria-live="polite">
      <Question text={turn.query} />
      <LiveSteps
        steps={turn.steps.map(asStepView)}
        pending={turn.phase === 'streaming'}
        onSelect={onSelect}
      />
      {text ? (
        <Answer
          text={text}
          citations={answer?.citations ?? []}
          documents={documents}
          onSelect={onSelect}
          truncated={answer?.truncated}
          refused={answer?.refused ?? undefined}
        />
      ) : null}
    </div>
  )
}
