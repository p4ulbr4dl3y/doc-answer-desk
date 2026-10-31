import { Link } from '@tanstack/react-router'
import { useEffect, useMemo, useRef } from 'react'

import { usePages } from '@/api/queries'
import type { Citation } from '@/api/types'
import { cleanSnippet } from '@/lib/answer'
import { pageBlocks } from '@/lib/document'
import { pageLabel } from '@/lib/format'

import { DocumentView } from './DocumentView'
import type { DocumentRef } from './Answer'
import { Button, EmptyState, ErrorNotice, Spinner } from './ui'

/**
 * The passage behind a citation. A sheet on a phone, a centred card on a desktop, and a
 * real dialog for a screen reader: focus enters, Tab stays inside, Escape closes and focus
 * returns to the source button.
 */
export function CitationDialog({
  citation,
  document: documentRef,
  onClose,
}: {
  citation: Citation
  document: DocumentRef | undefined
  onClose: () => void
}) {
  const pages = usePages(citation.document_id, citation.page_from, citation.page_to)
  const card = useRef<HTMLDivElement>(null)
  const restoreTo = useRef<HTMLElement | null>(null)

  // A stale citation is a fact the server already told us; an empty window from an
  // unknown id is the same fact when the citation was opened before the lookup finished.
  const gone =
    documentRef?.missing === true ||
    (documentRef === undefined && pages.data !== undefined && pages.data.page_count === 0)
  const title = documentRef?.title ?? (gone ? 'Документ больше не в корпусе' : 'Документ')

  const rendered = useMemo(
    () => (pages.data?.pages ?? []).map((page) => ({ page, blocks: pageBlocks(page) })),
    [pages.data],
  )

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

            {gone ? (
              <EmptyState title="Документа больше нет в корпусе">
                Его удалили или переиндексировали. Фрагмент выше сохранён вместе с ответом.
              </EmptyState>
            ) : (
              <>
                {pages.isPending ? (
                  <div className="mt-2">
                    <Spinner label="Загружаю страницы…" />
                  </div>
                ) : null}

                {pages.isError ? (
                  <div className="mt-2">
                    <ErrorNotice
                      error={pages.error}
                      title="Страницы не загрузились"
                      onRetry={() => void pages.refetch()}
                    />
                  </div>
                ) : null}

                {pages.data ? (
                  rendered.length === 0 ? (
                    <EmptyState title="Здесь уже нет текста">
                      Документ могли переиндексировать: ссылка устарела, но это не ошибка.
                    </EmptyState>
                  ) : (
                    <ol className="mt-2 space-y-2">
                      {rendered.map(({ page, blocks }) => {
                        // The citation starts on `page_from`; later pages are the rest of it.
                        const active = page.index === citation.page_from
                        return (
                          <li
                            key={page.index}
                            className={`rounded-lg border px-3 py-2 ${
                              active ? 'border-amber-400 bg-amber-50' : 'border-neutral-200'
                            }`}
                          >
                            <p className="mb-1 text-xs text-neutral-500">
                              {pageLabel(page.index, page.index)}
                            </p>
                            <DocumentView blocks={blocks} query="" />
                          </li>
                        )
                      })}
                    </ol>
                  )
                ) : null}
              </>
            )}
          </section>
        </div>

        {gone ? null : (
          <footer className="flex items-center justify-end gap-2 border-t border-neutral-200 px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
            <Link
              to="/corpus/$documentId"
              params={{ documentId: citation.document_id }}
              search={{
                page_from: citation.page_from,
                page_to: citation.page_to,
              }}
              className="inline-flex min-h-11 items-center rounded-md bg-neutral-900 px-3.5 py-2 text-sm font-medium text-white transition-colors hover:bg-neutral-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-neutral-900"
            >
              Открыть в документе
            </Link>
          </footer>
        )}
      </div>
    </div>
  )
}
