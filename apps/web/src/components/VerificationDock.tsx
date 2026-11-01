import { Link } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'

import { usePages } from '@/api/queries'
import type { Citation } from '@/api/types'
import { snippetText } from '@/lib/answer'
import { citationKey } from '@/lib/citation'
import { pageBlocks } from '@/lib/document'
import { pageLabel } from '@/lib/format'
import { isTypingTarget } from '@/lib/keys'

import type { DocumentRef } from './Answer'
import { DocumentView } from './DocumentView'
import { Button, EmptyState, ErrorNotice, Spinner } from './ui'

/** The name the document screen shows: the OCR heading, else the stored title. */
function documentTitle(documents: Map<string, DocumentRef>, documentId: string): string {
  const ref = documents.get(documentId)
  if (ref?.missing) return 'Документ недоступен'
  return ref?.title ?? 'Документ'
}

/**
 * The passage behind a citation, next to the answer rather than on top of it. On a wide
 * screen this is a column with tabs; on a phone it is a sheet that leaves the dialogue
 * visible. Nothing here locks the page: reading a source is not a mode.
 */
export function VerificationDock({
  open,
  activeKey,
  documents,
  onActivate,
  onClose,
  onCloseAll,
}: {
  open: readonly Citation[]
  activeKey: string | null
  documents: Map<string, DocumentRef>
  onActivate: (key: string) => void
  onClose: (key: string) => void
  onCloseAll: () => void
}) {
  const active = open.find((citation) => citationKey(citation) === activeKey) ?? open.at(-1)
  const activeTab = active ? citationKey(active) : null

  // Escape closes the sheet, as it closes every transient surface on the screen.
  const closeAll = useRef(onCloseAll)
  useEffect(() => {
    closeAll.current = onCloseAll
  }, [onCloseAll])
  useEffect(() => {
    if (open.length === 0) return
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') closeAll.current()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open.length])

  // J/K and the arrows walk the open sources, so a citation can be read without aiming.
  useEffect(() => {
    if (open.length < 2) return
    function onKey(event: KeyboardEvent) {
      if (isTypingTarget(event.target)) return
      const forward = event.key === 'j' || event.key === 'J' || event.key === 'ArrowRight'
      const back = event.key === 'k' || event.key === 'K' || event.key === 'ArrowLeft'
      if (!forward && !back) return
      const index = open.findIndex((citation) => citationKey(citation) === activeTab)
      if (index === -1) return
      const next = (index + (forward ? 1 : -1) + open.length) % open.length
      const citation = open[next]
      if (citation) onActivate(citationKey(citation))
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, activeTab, onActivate])

  // The sheet follows the finger instead of jumping: a drag that ends past the threshold
  // dismisses it, a short one relaxes back. Without the follow, a swipe feels like the
  // sheet ignored it and then vanished.
  const [drag, setDrag] = useState(0)
  const gesture = useRef<{ startY: number; startedAt: number } | null>(null)

  if (!active) return null

  const key = citationKey(active)

  function dragStart(event: ReactPointerEvent<HTMLDivElement>) {
    // A mouse does not drag a bottom sheet; it clicks or scrolls.
    if (event.pointerType === 'mouse') return
    // A touch pointer is captured by its target implicitly, so the move and up events keep
    // arriving at the handle after the finger has left it.
    gesture.current = { startY: event.clientY, startedAt: event.timeStamp }
  }

  function dragMove(event: ReactPointerEvent<HTMLDivElement>) {
    if (!gesture.current) return
    setDrag(Math.max(0, event.clientY - gesture.current.startY))
  }

  function dragEnd(event: ReactPointerEvent<HTMLDivElement>) {
    const start = gesture.current
    gesture.current = null
    if (!start) return
    const distance = event.clientY - start.startY
    const elapsed = Math.max(event.timeStamp - start.startedAt, 1)
    setDrag(0)
    // A flick counts even when it is short: velocity is what the hand meant.
    if (distance > 60 || (distance > 20 && distance / elapsed > 0.5)) onClose(key)
  }

  return (
    <aside
      aria-label="Проверка источников"
      style={{ transform: drag > 0 ? `translateY(${drag}px)` : undefined }}
      className={`fixed inset-x-0 bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-30 flex max-h-[70dvh] flex-col rounded-t-panel border border-rule-strong bg-sheet shadow-pop lg:sticky lg:top-20 lg:max-h-[calc(100dvh-7rem)] lg:self-start lg:rounded-panel lg:border-rule lg:shadow-none ${
        drag > 0 ? '' : 'transition-transform duration-150 ease-out-quick'
      }`}
    >
      <div
        className="flex touch-none items-center justify-center py-1.5 lg:hidden"
        onPointerDown={dragStart}
        onPointerMove={dragMove}
        onPointerUp={dragEnd}
        onPointerCancel={dragEnd}
      >
        <span className="h-1 w-10 rounded-full bg-rule-strong" aria-hidden="true" />
      </div>

      {open.length === 1 ? (
        <div className="flex items-center gap-2 border-b border-rule px-3 py-1">
          <h2
            className="min-w-0 flex-1 line-clamp-2 break-words font-serif text-title-sm leading-6 text-ink"
            title={documentTitle(documents, active.document_id)}
          >
            {documentTitle(documents, active.document_id)}
          </h2>
          <button
            type="button"
            onClick={() => onClose(key)}
            aria-label="Закрыть источник"
            className="flex size-11 shrink-0 items-center justify-center rounded-control text-xl leading-none text-ink-faint can-hover:bg-paper can-hover:text-ink lg:size-8"
          >
            ×
          </button>
        </div>
      ) : (
        <div className="flex items-start gap-2 border-b border-rule px-2 py-1.5">
          <div
            role="tablist"
            aria-label="Открытые источники"
            className="flex min-w-0 flex-1 gap-1 overflow-x-auto"
          >
            {open.map((citation) => {
              const tabKey = citationKey(citation)
              const label = documentTitle(documents, citation.document_id)
              const current = tabKey === key
              return (
                <span
                  key={tabKey}
                  className={`flex shrink-0 items-center rounded-control border ${
                    current ? 'border-ink bg-ink text-sheet' : 'border-rule bg-paper text-ink-soft'
                  }`}
                >
                  <button
                    type="button"
                    role="tab"
                    aria-selected={current}
                    onClick={() => onActivate(tabKey)}
                    className={`max-w-40 truncate py-2 pl-2.5 pr-1 text-caption ${
                      current ? 'font-medium' : 'can-hover:text-ink'
                    }`}
                    title={`${label}, ${pageLabel(citation.page_from, citation.page_to)}`}
                  >
                    {label}
                  </button>
                  <button
                    type="button"
                    onClick={() => onClose(tabKey)}
                    aria-label={`Закрыть «${label}»`}
                    className={`flex size-11 shrink-0 items-center justify-center rounded-control text-base leading-none lg:size-8 ${
                      current
                        ? 'text-sheet/75 can-hover:hover:text-sheet'
                        : 'text-ink-faint can-hover:hover:text-ink'
                    }`}
                  >
                    ×
                  </button>
                </span>
              )
            })}
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={onCloseAll}
            aria-label="Закрыть все источники"
            className="mt-0.5"
          >
            Закрыть все
          </Button>
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3">
        <CitationPanel key={key} citation={active} document={documents.get(active.document_id)} />
      </div>
    </aside>
  )
}

/** One source, read without losing the answer that cited it. */
function CitationPanel({
  citation,
  document: documentRef,
}: {
  citation: Citation
  document: DocumentRef | undefined
}) {
  const pages = usePages(citation.document_id, citation.page_from, citation.page_to)

  // A stale citation is a fact the server already told us; an empty window from an
  // unknown id is the same fact when the citation was opened before the lookup finished.
  const gone =
    documentRef?.missing === true ||
    (documentRef === undefined && pages.data !== undefined && pages.data.page_count === 0)
  const pageRange = pageLabel(citation.page_from, citation.page_to)

  const rendered = useMemo(
    () => (pages.data?.pages ?? []).map((page) => ({ page, blocks: pageBlocks(page) })),
    [pages.data],
  )

  const mediaType = pages.data?.media_type ?? ''
  const scanAvailable = mediaType === 'application/pdf' || mediaType.startsWith('image/')
  // `block_ids` is additive in the contract; a citation recorded before it existed has
  // no field at all on the wire, so the page opens without a highlight.
  const blockIds = citation.block_ids ?? []

  return (
    <div className="space-y-4">
      <section>
        {gone ? null : (
          <div className="flex min-h-11 items-center justify-between gap-2">
            {/* The document is named above the quote; here the page is what is new. */}
            <p className="numeric font-mono text-caption uppercase tracking-[0.12em] text-ink-faint">
              {pageRange}
            </p>
            <Link
              to="/corpus/$documentId"
              params={{ documentId: citation.document_id }}
              search={{ page_from: citation.page_from, page_to: citation.page_to }}
              className="inline-flex min-h-11 shrink-0 items-center text-caption font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 can-hover:decoration-ink"
            >
              Открыть документ
            </Link>
          </div>
        )}
        {/* The quoted passage is the evidence. It gets the marker as a rule, not as a
            background: a whole coloured box would compete with the page text below. */}
        <blockquote className="mt-2 border-l-2 border-marker pl-3">
          <p className="whitespace-pre-wrap break-words font-serif text-[15px] leading-[1.65] text-ink">
            {snippetText(citation.snippet)}
          </p>
        </blockquote>
      </section>

      <details className="group border-t border-rule pt-2">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2 py-1 text-caption font-medium text-ink-soft transition-colors can-hover:text-ink">
          <span>{gone ? 'Документ недоступен' : 'Страница целиком'}</span>
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            aria-hidden="true"
            className="size-4 transition-transform duration-150 ease-out-quick group-open:rotate-180"
          >
            <path d="m6 9 6 6 6-6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </summary>

        {gone ? (
          <EmptyState title="Документа больше нет">
            Его удалили или заменили новой версией. Фрагмент выше сохранён вместе с ответом.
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
                  Документ могли обновить: ссылка устарела, но это не ошибка.
                </EmptyState>
              ) : (
                <>
                  {blockIds.length === 0 ? (
                    <p className="mt-2 text-caption leading-5 text-ink-faint">
                      Не удалось точно определить место в документе. Показана вся страница.
                    </p>
                  ) : null}
                  <ol className="mt-2 space-y-3">
                    {rendered.map(({ page, blocks }) => {
                      return (
                        <li key={page.index} className="page-sheet px-3 py-3">
                          {rendered.length > 1 ? (
                            <p className="numeric mb-2 font-mono text-caption uppercase tracking-[0.12em] text-ink-faint">
                              {pageLabel(page.index, page.index)}
                            </p>
                          ) : null}
                          <DocumentView
                            blocks={blocks}
                            query=""
                            scan={
                              scanAvailable
                                ? {
                                    documentId: citation.document_id,
                                    page,
                                    blockIds,
                                    defaultMode: 'split',
                                    expandable: true,
                                    flat: true,
                                  }
                                : undefined
                            }
                          />
                        </li>
                      )
                    })}
                  </ol>
                </>
              )
            ) : null}
          </>
        )}
      </details>
    </div>
  )
}
