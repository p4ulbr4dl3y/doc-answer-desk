import type { Citation, SessionMessage } from '@/api/types'

import { Answer } from './Answer'
import type { DocumentRef } from './Answer'
import { EmptyState } from './ui'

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
    <ol className="space-y-6" aria-live="polite" aria-relevant="additions text">
      {messages.map((message) => (
        <li key={message.seq}>
          {message.role === 'user' ? (
            <div className="ml-auto max-w-2xl rounded-2xl bg-neutral-900 px-4 py-2.5 text-sm text-white">
              <p className="whitespace-pre-wrap">{message.text}</p>
            </div>
          ) : (
            <Answer
              text={message.text}
              citations={message.citations}
              ts={message.ts}
              documents={documents}
              onSelect={onSelect}
            />
          )}
        </li>
      ))}
    </ol>
  )
}
