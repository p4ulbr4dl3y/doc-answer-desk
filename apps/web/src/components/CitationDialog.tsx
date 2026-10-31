import { Link } from '@tanstack/react-router'
import { useEffect, useMemo, useRef } from 'react'

import { useChunks } from '@/api/queries'
import type { Citation } from '@/api/types'
import { cleanSnippet } from '@/lib/answer'
import { parseDocument, trimOverlap } from '@/lib/document'
import { pageLabel } from '@/lib/format'

import { DocumentView } from './DocumentView'
import { Button, EmptyState, ErrorNotice, Spinner } from './ui'

/**
 * The passage behind a citation. A sheet on a phone, a centred card on a desktop, and a
 * real dialog for a screen reader: focus enters, Tab stays inside, Escape closes and focus
 * returns to the source button.
 */
export function CitationDialog({
  citation,
  title,
  onClose,
}: {
  citation: Citation
  title: string
  onClose: () => void
}) {
  const chunks = useChunks(citation.document_id, citation.page_from, citation.page_to)
  const card = useRef<HTMLDivElement>(null)
  const restoreTo = useRef<HTMLElement | null>(null)

  const rendered = useMemo(() => {
    const list = chunks.data?.chunks ?? []
    return list.map((chunk, index) => ({
      chunk,
      blocks: parseDocument(trimOverlap(list[index - 1]?.text, chunk.text)),
    }))
  }, [chunks.data])

  useEffect(() => {
    restoreTo.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = overflow
      restoreTo.current?.focus()
    }
  }, [])

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
        return
      }
      if (event.key !== 'Tab' || !card.current) return
      const focusable = card.current.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])',
      )
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (!first || !last) return
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <div
      className="fixed inset-0 z-40 flex items-end justify-center bg-neutral-900/40 sm:items-center sm:p-6"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div
        ref={card}
        role="dialog"
        aria-modal="true"
        aria-labelledby="citation-title"
        className="flex max-h-[92dvh] w-full max-w-2xl flex-col rounded-t-2xl bg-white shadow-xl sm:rounded-2xl"
      >
        <header className="flex items-start justify-between gap-3 border-b border-neutral-200 px-4 py-3">
          <div className="min-w-0">
            <h2 id="citation-title" className="truncate text-sm font-semibold" title={title}>
              {title}
            </h2>
            <p className="mt-0.5 text-xs text-neutral-500">
              {pageLabel(citation.page_from, citation.page_to)}
            </p>
          </div>
          <Button autoFocus variant="ghost" size="sm" onClick={onClose} aria-label="Закрыть">
            Закрыть
          </Button>
        </header>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-3">
          <section>
            <h3 className="text-xs font-medium uppercase tracking-wide text-neutral-500">
              Фрагмент в ответе
            </h3>
            <blockquote className="mt-1 rounded-lg border-l-2 border-amber-400 bg-amber-50 px-3 py-2 text-sm text-neutral-800">
              <p className="whitespace-pre-wrap break-words">{cleanSnippet(citation.snippet)}</p>
            </blockquote>
          </section>

          <section>
            <h3 className="text-xs font-medium uppercase tracking-wide text-neutral-500">
              Текст документа
            </h3>

            {chunks.isPending ? (
              <div className="mt-2">
                <Spinner label="Загружаю страницы…" />
              </div>
            ) : null}

            {chunks.isError ? (
              <div className="mt-2">
                <ErrorNotice
                  error={chunks.error}
                  title="Страницы не загрузились"
                  onRetry={() => void chunks.refetch()}
                />
              </div>
            ) : null}

            {chunks.data ? (
              rendered.length === 0 ? (
                <EmptyState title="Здесь уже нет текста">
                  Документ могли переиндексировать: ссылка устарела, но это не ошибка.
                </EmptyState>
              ) : (
                <ol className="mt-2 space-y-2">
                  {rendered.map(({ chunk, blocks }) => {
                    const active = chunk.chunk_id === citation.chunk_id
                    return (
                      <li
                        key={chunk.chunk_id}
                        className={`rounded-lg border px-3 py-2 ${
                          active ? 'border-amber-400 bg-amber-50' : 'border-neutral-200'
                        }`}
                      >
                        <p className="mb-1 text-xs text-neutral-500">
                          {pageLabel(chunk.page_from, chunk.page_to)}
                        </p>
                        <DocumentView blocks={blocks} query="" />
                      </li>
                    )
                  })}
                </ol>
              )
            ) : null}
          </section>
        </div>

        <footer className="flex items-center justify-end gap-2 border-t border-neutral-200 px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
          <Link
            to="/corpus/$documentId"
            params={{ documentId: citation.document_id }}
            search={{
              page_from: citation.page_from,
              page_to: citation.page_to,
              chunk: citation.chunk_id,
            }}
            className="inline-flex min-h-11 items-center rounded-md bg-neutral-900 px-3.5 py-2 text-sm font-medium text-white transition-colors hover:bg-neutral-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-neutral-900"
          >
            Открыть в документе
          </Link>
        </footer>
      </div>
    </div>
  )
}
