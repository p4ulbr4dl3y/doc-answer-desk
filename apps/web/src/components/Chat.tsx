import { Link } from '@tanstack/react-router'

import { useChunks } from '@/api/queries'
import type { Citation, SessionMessage } from '@/api/types'
import { documentName, formatDate, pageLabel, shortId } from '@/lib/format'

import { Button, EmptyState, ErrorNotice, Spinner } from './ui'

function CitationChips({
  citations,
  activeChunkId,
  onSelect,
}: {
  citations: Citation[]
  activeChunkId?: string
  onSelect: (citation: Citation) => void
}) {
  if (citations.length === 0) return null
  return (
    <ul className="mt-3 flex flex-wrap gap-2">
      {citations.map((citation, index) => {
        const active = citation.chunk_id === activeChunkId
        return (
          <li key={`${citation.chunk_id}-${index}`}>
            <button
              type="button"
              onClick={() => onSelect(citation)}
              className={`rounded-md border px-2 py-1 text-left text-xs transition-colors ${
                active
                  ? 'border-amber-400 bg-amber-50 text-amber-950'
                  : 'border-neutral-300 bg-white text-neutral-700 hover:border-neutral-500'
              }`}
            >
              <span className="font-medium">
                [{index + 1}] {pageLabel(citation.page_from, citation.page_to)}
              </span>
              <span className="ml-2 text-neutral-500">{shortId(citation.document_id)}</span>
            </button>
          </li>
        )
      })}
    </ul>
  )
}

export function ChatMessages({
  messages,
  activeChunkId,
  onSelect,
}: {
  messages: SessionMessage[]
  activeChunkId?: string
  onSelect: (citation: Citation) => void
}) {
  if (messages.length === 0) {
    return <EmptyState title="Диалог пуст">Задайте первый вопрос в поле ниже.</EmptyState>
  }
  return (
    <ol className="space-y-6">
      {messages.map((message) => (
        <li key={message.seq}>
          {message.role === 'user' ? (
            <div className="ml-auto max-w-2xl rounded-xl bg-neutral-900 px-4 py-2.5 text-sm text-white">
              <p className="whitespace-pre-wrap">{message.text}</p>
            </div>
          ) : (
            <article className="max-w-3xl">
              <div className="flex items-baseline gap-2 text-xs text-neutral-500">
                <span className="font-medium text-neutral-700">ассистент</span>
                <span>{formatDate(message.ts)}</span>
              </div>
              <p className="prose-text mt-1">{message.text}</p>
              <CitationChips
                citations={message.citations}
                activeChunkId={activeChunkId}
                onSelect={onSelect}
              />
            </article>
          )}
        </li>
      ))}
    </ol>
  )
}

/**
 * The text behind a citation, read as a page window. The chunk that produced the citation
 * is highlighted, but the whole window is shown: the answer may lean on the neighbouring
 * paragraph, and the reader should see it without another click.
 */
export function CitationPanel({ citation, onClose }: { citation: Citation; onClose: () => void }) {
  const chunks = useChunks(citation.document_id, citation.page_from, citation.page_to)

  return (
    <aside className="fixed inset-x-0 bottom-0 z-30 max-h-[75dvh] overflow-y-auto rounded-t-2xl border border-neutral-200 bg-white shadow-2xl lg:sticky lg:top-20 lg:z-auto lg:max-h-none lg:self-start lg:overflow-visible lg:rounded-xl lg:shadow-sm">
      <header className="flex items-start justify-between gap-3 border-b border-neutral-200 px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold">Цитата</h2>
          <p className="mt-0.5 text-xs text-neutral-500">
            {pageLabel(citation.page_from, citation.page_to)} ·{' '}
            <span className="font-mono">{shortId(citation.document_id, 12)}</span>
          </p>
        </div>
        <Button variant="ghost" size="sm" onClick={onClose} aria-label="Закрыть цитату">
          Закрыть
        </Button>
      </header>

      <div className="space-y-4 px-4 py-3">
        <blockquote className="rounded-md border-l-2 border-amber-400 bg-amber-50 px-3 py-2 text-sm text-neutral-800">
          <p className="whitespace-pre-wrap">{citation.snippet}</p>
        </blockquote>

        {chunks.isPending ? <Spinner label="Загружаю окно…" /> : null}

        {chunks.isError ? <ErrorNotice error={chunks.error} title="Окно не загрузилось" /> : null}

        {chunks.data ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="min-w-0 truncate text-xs text-neutral-600">
                {documentName(chunks.data.source, chunks.data.document_id)}
              </p>
              <Link
                to="/corpus/$documentId"
                params={{ documentId: citation.document_id }}
                search={{
                  page_from: citation.page_from,
                  page_to: citation.page_to,
                  chunk: citation.chunk_id,
                }}
                className="text-xs font-medium text-sky-800 underline-offset-2 hover:underline"
              >
                Открыть в документе
              </Link>
            </div>

            {chunks.data.chunks.length === 0 ? (
              <EmptyState title="В этом окне нет фрагментов">
                Документ мог быть переиндексирован: цитата устарела, но это не ошибка.
              </EmptyState>
            ) : (
              <ol className="space-y-2">
                {chunks.data.chunks.map((chunk) => {
                  const active = chunk.chunk_id === citation.chunk_id
                  return (
                    <li
                      key={chunk.chunk_id}
                      className={`rounded-md border px-3 py-2 ${
                        active ? 'border-amber-400 bg-amber-50' : 'border-neutral-200'
                      }`}
                    >
                      <p className="mb-1 text-xs text-neutral-500">
                        {pageLabel(chunk.page_from, chunk.page_to)}
                      </p>
                      <p className="prose-text">{chunk.text}</p>
                    </li>
                  )
                })}
              </ol>
            )}
          </>
        ) : null}
      </div>
    </aside>
  )
}
