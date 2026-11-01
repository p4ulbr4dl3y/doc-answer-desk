import { Link } from '@tanstack/react-router'
import { useEffect, useMemo, useRef } from 'react'
import type { TouchEvent } from 'react'

import { usePages } from '@/api/queries'
import type { Citation } from '@/api/types'
import { cleanSnippet } from '@/lib/answer'
import { citationKey } from '@/lib/citation'
import { pageBlocks } from '@/lib/document'
import { pageLabel } from '@/lib/format'
import { isTypingTarget } from '@/lib/keys'

import type { DocumentRef } from './Answer'
import { DocumentView } from './DocumentView'
import { Button, EmptyState, ErrorNotice, Spinner } from './ui'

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

  if (!active) return null

  const key = citationKey(active)

  function touchEnd(event: TouchEvent<HTMLDivElement>) {
    const start = event.currentTarget.dataset.touchY
    const end = event.changedTouches[0]?.clientY
    if (start && end && end - Number(start) > 60) onClose(key)
  }

  return (
    <aside
      aria-label="Проверка источников"
      className="fixed inset-x-0 bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-30 flex max-h-[70dvh] flex-col rounded-t-panel border border-rule-strong bg-sheet shadow-pop lg:static lg:max-h-[calc(100dvh-7rem)] lg:self-start lg:rounded-panel lg:border-rule lg:shadow-none"
    >
      <div
        className="flex items-center justify-center py-1.5 lg:hidden"
        onTouchStart={(event) =>
          (event.currentTarget.dataset.touchY = String(event.touches[0]?.clientY ?? ''))
        }
        onTouchEnd={touchEnd}
      >
        <span className="h-1 w-10 rounded-full bg-rule-strong" aria-hidden="true" />
      </div>

      <div className="flex items-start gap-2 border-b border-rule px-2 py-1.5">
        <div
          role="tablist"
          aria-label="Открытые источники"
          className="flex min-w-0 flex-1 gap-1 overflow-x-auto"
        >
          {open.map((citation) => {
            const tabKey = citationKey(citation)
            const ref = documents.get(citation.document_id)
            const label = ref?.title ?? 'Документ'
            return (
              <span
                key={tabKey}
                className={`flex shrink-0 items-center rounded-[3px] border text-[12px] ${
                  tabKey === key
                    ? 'border-ink bg-ink text-sheet'
                    : 'border-rule bg-paper text-ink-soft'
                }`}
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={tabKey === key}
                  onClick={() => onActivate(tabKey)}
                  className="max-w-40 truncate px-2 py-1"
                  title={`${label}, ${pageLabel(citation.page_from, citation.page_to)}`}
                >
                  {label}
                </button>
                <button
                  type="button"
                  onClick={() => onClose(tabKey)}
                  aria-label={`Закрыть ${label}`}
                  className={`px-1.5 py-1 ${
                    tabKey === key
                      ? 'text-sheet/60 hover:text-sheet'
                      : 'text-ink-faint hover:text-ink'
                  }`}
                >
                  ×
                </button>
              </span>
            )
          })}
        </div>
        <Button variant="ghost" size="sm" onClick={onCloseAll} aria-label="Закрыть все источники">
          Закрыть
        </Button>
      </div>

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
  const title = documentRef?.title ?? (gone ? 'Документ больше недоступен' : 'Документ')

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
        <h2 className="truncate font-serif text-[16px] leading-6 text-ink" title={title}>
          {title}
        </h2>
        <p className="numeric mt-0.5 font-mono text-[11px] text-ink-faint">
          {pageLabel(citation.page_from, citation.page_to)}
        </p>
        {/* The quoted passage is the evidence: it gets the marker, not a coloured edge. */}
        <blockquote className="marker-soft mt-2 px-3 py-2">
          <p className="whitespace-pre-wrap break-words font-serif text-[15px] leading-[1.65] text-ink">
            {cleanSnippet(citation.snippet)}
          </p>
        </blockquote>
      </section>

      <section>
        <h3 className="rule-label border-b border-rule pb-1.5">Текст документа</h3>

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
                    <p className="mt-2 text-[12px] leading-5 text-ink-faint">
                      В цитате не сохранено, какое место страницы её подтверждает: показана вся
                      страница без подсветки.
                    </p>
                  ) : null}
                  <ol className="mt-2 space-y-3">
                    {rendered.map(({ page, blocks }) => {
                      // The citation starts on `page_from`; later pages are the rest of it.
                      const current = page.index === citation.page_from
                      return (
                        <li
                          key={page.index}
                          className={`border px-4 py-3 ${
                            current ? 'border-rule-strong bg-sheet' : 'border-rule'
                          }`}
                        >
                          <p className="numeric mb-2 font-mono text-[11px] uppercase tracking-[0.12em] text-ink-faint">
                            {pageLabel(page.index, page.index)}
                          </p>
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
      </section>

      {gone ? null : (
        <Link
          to="/corpus/$documentId"
          params={{ documentId: citation.document_id }}
          search={{
            page_from: citation.page_from,
            page_to: citation.page_to,
          }}
          className="inline-flex min-h-11 items-center rounded-control bg-ink px-3.5 py-2 text-[13px] font-medium text-sheet transition-colors duration-150 ease-out-quick hover:bg-ink-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
        >
          Открыть в документе
        </Link>
      )}
    </div>
  )
}
