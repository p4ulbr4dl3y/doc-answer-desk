import { Link, useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { can, useDeleteDocument, useMe, usePages, useUpdateDocumentMeta } from '@/api/queries'
import { ActionsMenu } from '@/components/ActionsMenu'
import { DocumentView, ViewSwitch } from '@/components/DocumentView'
import type { ViewMode } from '@/components/DocumentView'
import {
  Button,
  Card,
  CloseButton,
  EmptyState,
  ErrorNotice,
  PageHeader,
  Spinner,
} from '@/components/ui'
import type { Block } from '@/lib/document'
import { countHits, pageBlocks, withoutLeadingTitle } from '@/lib/document'
import { documentName, pageLabel, pagesLabel } from '@/lib/format'
import { isTypingTarget } from '@/lib/keys'
import type { DocumentSearch } from '@/lib/search'
import { CORPUS_PAGE_SIZE, intValue } from '@/lib/search'
import { usePageTitle } from '@/lib/title'

function humanPage(value: FormDataEntryValue | null): number | undefined {
  const page = intValue(value, { min: 1 })
  return page === undefined ? undefined : page - 1
}

function PageWindowForm({
  from,
  to,
  pageCount,
  onSubmit,
}: {
  from?: number
  to?: number
  pageCount: number
  onSubmit: (window: { page_from?: number; page_to?: number }) => void
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const startPage = humanPage(data.get('from'))
    const endPage = humanPage(data.get('to'))
    if (startPage === undefined && endPage === undefined) {
      onSubmit({})
      return
    }
    // A range past the last page is not a range the document has: it would open an empty
    // screen and read as a broken document, so the form stops at the last page.
    const last = Math.max(0, pageCount - 1)
    const start = Math.min(startPage ?? endPage ?? 0, last)
    const end = Math.min(endPage ?? startPage ?? 0, last)
    onSubmit({ page_from: Math.min(start, end), page_to: Math.max(start, end) })
  }

  return (
    <form onSubmit={submit} className="grid w-full grid-cols-2 gap-2">
      <label className="text-caption text-ink-soft">
        со страницы
        <input
          name="from"
          type="number"
          min={1}
          max={pageCount}
          inputMode="numeric"
          defaultValue={from === undefined ? '' : from + 1}
          className="field numeric mt-1 w-full font-mono"
        />
      </label>
      <label className="text-caption text-ink-soft">
        по страницу
        <input
          name="to"
          type="number"
          min={1}
          max={pageCount}
          inputMode="numeric"
          defaultValue={to === undefined ? '' : to + 1}
          className="field numeric mt-1 w-full font-mono"
        />
      </label>
      <Button type="submit" size="sm" className="col-span-2 w-full">
        Показать
      </Button>
    </form>
  )
}

export function DocumentScreen() {
  const { documentId } = useParams({ from: '/corpus/$documentId' })
  const search = useSearch({ from: '/corpus/$documentId' })
  const navigate = useNavigate()

  const me = useMe()
  const allowed = can(me.data, 'ingest')

  const pages = usePages(documentId, search.page_from, search.page_to)
  const remove = useDeleteDocument()

  const firstPageRef = useRef<HTMLLIElement | null>(null)
  const pagesRef = useRef<HTMLDivElement>(null)
  const pagesButtonRef = useRef<HTMLButtonElement>(null)

  const [query, setQuery] = useState('')
  const [hit, setHit] = useState(0)
  // One view mode for the whole document: switching it once should show every page the
  // same way, not leave the reader flipping a switch on each sheet. The mode is tagged
  // with the document it belongs to, so another document starts from text without an
  // effect that resets state after the first paint.
  const [view, setView] = useState<{ id: string; mode: ViewMode }>({ id: documentId, mode: 'text' })
  const viewMode = view.id === documentId ? view.mode : 'text'
  const setViewMode = (mode: ViewMode) => setView({ id: documentId, mode })
  const [pagesOpen, setPagesOpen] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [draft, setDraft] = useState('')
  const rename = useUpdateDocumentMeta()

  const windowed = search.page_from !== undefined && search.page_to !== undefined
  const span = windowed ? (search.page_to ?? 0) - (search.page_from ?? 0) : 0
  const pageCount = pages.data?.page_count ?? 0
  // A one-page document has nothing to page through: the window form, the "whole document"
  // reset and the page arrows would all be controls without a job.
  const multiPage = pageCount > 1

  /** The canonical pages are the document; the reader renders them as they were OCR'd. */
  const canonical = useMemo(
    () =>
      (pages.data?.pages ?? []).map((page) => ({
        page,
        blocks: pageBlocks(page),
      })),
    [pages.data],
  )

  const blocks = useMemo<Block[]>(() => canonical.flatMap((item) => item.blocks), [canonical])

  const hits = useMemo(() => countHits(blocks, query), [blocks, query])

  const title = documentName(
    pages.data ?? {
      document_id: documentId,
      title: '',
      source_name: '',
      source: '',
    },
  )

  const spanPages = canonical.length
    ? {
        from: canonical[0]?.page.index ?? 0,
        to: canonical[canonical.length - 1]?.page.index ?? 0,
      }
    : null

  function open(next: DocumentSearch) {
    void navigate({ to: '/corpus/$documentId', params: { documentId }, search: next })
  }

  function shift(delta: number) {
    if (!windowed) return
    const last = Math.max(0, pageCount - 1)
    const start = Math.min(Math.max(0, (search.page_from ?? 0) + delta), last)
    open({ page_from: start, page_to: Math.min(start + span, last) })
  }

  function jump(index: number) {
    const marks = document.querySelectorAll<HTMLElement>('[data-hit]')
    if (marks.length === 0) return
    const next = ((index % marks.length) + marks.length) % marks.length
    marks[next]?.scrollIntoView({ block: 'center', inline: 'center' })
    setHit(next)
  }

  // A citation link points at a page window, which may start far down the document. One
  // frame after the commit the router has stopped scrolling and the first page can be put
  // under the sticky toolbar.
  useEffect(() => {
    if (search.page_from === undefined) return
    const frame = requestAnimationFrame(() => {
      firstPageRef.current?.scrollIntoView({ block: 'start' })
    })
    return () => cancelAnimationFrame(frame)
  }, [search.page_from, search.page_to, pages.data])

  // A new query starts from its first match, not from wherever the reader was.
  useEffect(() => {
    if (query.trim().length < 2) return
    const frame = requestAnimationFrame(() => jump(0))
    return () => cancelAnimationFrame(frame)
  }, [query])

  // J/K and the arrows move one page at a time. A window is only what is loaded, so the
  // window moves; the whole document is already on screen, so scrolling is enough.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.metaKey || event.ctrlKey || event.altKey) return
      if (isTypingTarget(event.target)) return
      const forward = event.key === 'j' || event.key === 'J' || event.key === 'ArrowRight'
      const back = event.key === 'k' || event.key === 'K' || event.key === 'ArrowLeft'
      if (!forward && !back) return

      if (windowed) {
        const last = Math.max(0, pageCount - 1)
        const start = Math.min(Math.max(0, (search.page_from ?? 0) + (forward ? 1 : -1)), last)
        void navigate({
          to: '/corpus/$documentId',
          params: { documentId },
          search: { page_from: start, page_to: Math.min(start + span, last) },
        })
        return
      }

      const cards = Array.from(document.querySelectorAll<HTMLElement>('[data-page-index]'))
      if (cards.length === 0) return
      let current = -1
      cards.forEach((card, index) => {
        if (card.getBoundingClientRect().top <= 120) current = index
      })
      const target = Math.min(cards.length - 1, Math.max(0, current + (forward ? 1 : -1)))
      cards[target]?.scrollIntoView({ block: 'start', behavior: 'smooth' })
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [windowed, span, pageCount, search.page_from, search.page_to, documentId, navigate])

  // A page number is a way to move through a document, not a fact about a one-page one.
  const meta = spanPages && multiPage ? pagesLabel(spanPages.from, spanPages.to) : ''
  const subtitle = meta

  const mediaType = pages.data?.media_type ?? ''
  const scanAvailable = mediaType === 'application/pdf' || mediaType.startsWith('image/')

  usePageTitle(title || 'Документ')

  useEffect(() => {
    if (!pagesOpen) return
    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node
      if (pagesRef.current?.contains(target) || pagesButtonRef.current?.contains(target)) return
      setPagesOpen(false)
    }
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      setPagesOpen(false)
      pagesButtonRef.current?.focus()
    }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [pagesOpen])

  async function deleteDocument() {
    try {
      await remove.mutateAsync(documentId)
      await navigate({ to: '/corpus', search: { limit: CORPUS_PAGE_SIZE } })
    } catch {
      // Rendered below; the reader stays so the failure is visible next to the document.
    }
  }

  async function saveTitle() {
    const next = draft.trim()
    if (!next || rename.isPending) return
    if (next === title) {
      setRenaming(false)
      return
    }
    try {
      await rename.mutateAsync({ documentId, title: next })
      setRenaming(false)
    } catch {
      // The old name stays on screen; the failure is shown under the header.
    }
  }

  return (
    <div className="mx-auto w-full max-w-3xl space-y-5">
      <div className="relative">
        <PageHeader
          back={
            <Link
              to="/corpus"
              search={{ limit: CORPUS_PAGE_SIZE }}
              className="inline-flex min-h-11 items-center gap-1 text-caption text-ink-soft transition-colors hover:text-ink md:min-h-6"
            >
              <span aria-hidden="true">←</span> Документы
            </Link>
          }
          eyebrow={subtitle || undefined}
          title={<span className="break-words">{title}</span>}
          actions={
            <>
              {windowed && multiPage ? (
                <Button variant="secondary" size="sm" onClick={() => open({})}>
                  Весь документ
                </Button>
              ) : null}
              <Button
                variant="ghost"
                size="sm"
                onClick={() => window.print()}
                className="print-hide"
              >
                Печать
              </Button>
              {multiPage ? (
                <Button
                  ref={pagesButtonRef}
                  variant="ghost"
                  size="sm"
                  aria-expanded={pagesOpen}
                  onClick={() => setPagesOpen((value) => !value)}
                >
                  Страницы
                  <svg
                    viewBox="0 0 12 8"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.6"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                    className={`size-3 transition-transform duration-150 ease-out-quick ${
                      pagesOpen ? 'rotate-180' : ''
                    }`}
                  >
                    <path d="M1 1.5 6 6.5l5-5" />
                  </svg>
                </Button>
              ) : null}
              {/* Rename and delete are document-wide, rare actions: they live behind one
                  menu instead of competing with the reading tools in the header. */}
              {allowed ? (
                <ActionsMenu
                  label="Действия с документом"
                  items={[
                    {
                      label: 'Переименовать',
                      onSelect: () => {
                        setDraft(title)
                        setRenaming(true)
                      },
                    },
                    {
                      label: 'Удалить документ',
                      danger: true,
                      onSelect: () => setConfirmDelete(true),
                    },
                  ]}
                />
              ) : null}
            </>
          }
        />

        {pagesOpen && multiPage ? (
          <div
            ref={pagesRef}
            className="mt-4 max-h-[70dvh] overflow-y-auto rounded-panel border border-rule bg-sheet p-3 md:absolute md:right-0 md:top-full md:z-20 md:mt-2 md:w-80 md:border-rule-strong md:shadow-pop"
          >
            <div className="mb-2 flex items-center justify-between gap-2 border-b border-rule pb-1.5">
              <p className="text-small font-medium text-ink">Страницы</p>
              <CloseButton
                label="Закрыть страницы"
                onClick={() => {
                  setPagesOpen(false)
                  pagesButtonRef.current?.focus()
                }}
              />
            </div>
            <PageWindowForm
              key={`${search.page_from ?? 'all'}-${search.page_to ?? 'all'}`}
              from={search.page_from}
              to={search.page_to}
              pageCount={pageCount}
              onSubmit={(next) => {
                setPagesOpen(false)
                open(next)
              }}
            />
            <p className="mt-2 text-caption leading-5 text-ink-faint">
              Оставьте поля пустыми, чтобы увидеть весь документ.
            </p>
          </div>
        ) : null}

        {renaming ? (
          <form
            className="mt-4 flex flex-wrap items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              void saveTitle()
            }}
          >
            <label className="min-w-0 flex-1 basis-56">
              <span className="sr-only">Новое название документа</span>
              <input
                autoFocus
                value={draft}
                maxLength={300}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') setRenaming(false)
                }}
                className="field"
              />
            </label>
            <Button type="submit" size="sm" disabled={rename.isPending || !draft.trim()}>
              {rename.isPending ? 'Сохраняю…' : 'Сохранить'}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setRenaming(false)}
              disabled={rename.isPending}
            >
              Отмена
            </Button>
          </form>
        ) : null}

        {confirmDelete ? (
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <span className="text-small text-ink-soft">Удалить «{title}»?</span>
            <Button
              variant="danger"
              size="sm"
              onClick={() => void deleteDocument()}
              disabled={remove.isPending}
            >
              {remove.isPending ? 'Удаляю…' : 'Удалить'}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setConfirmDelete(false)}>
              Отмена
            </Button>
          </div>
        ) : null}
      </div>

      {rename.isError ? <ErrorNotice error={rename.error} title="Название не сохранилось" /> : null}
      {remove.isError ? <ErrorNotice error={remove.error} title="Документ не удалился" /> : null}

      {windowed && multiPage && canonical.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2 text-caption text-ink-faint">
          <span>Показаны: {pagesLabel(search.page_from ?? 0, search.page_to ?? 0)}</span>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => shift(-(span + 1))}
            disabled={(search.page_from ?? 0) === 0}
          >
            ← Раньше
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => shift(span + 1)}
            disabled={(search.page_to ?? 0) >= pageCount - 1}
          >
            Позже →
          </Button>
        </div>
      ) : null}

      <div className="sticky top-[env(safe-area-inset-top)] z-10 -mx-1 bg-paper/95 px-1 py-2 backdrop-blur md:top-14">
        <div className="flex flex-wrap items-center gap-2">
          <label className="min-w-0 flex-1">
            <span className="sr-only">Найти в документе</span>
            <input
              type="search"
              value={query}
              onChange={(event) => {
                setHit(0)
                setQuery(event.target.value)
              }}
              placeholder="Найти в документе"
              className="field"
            />
          </label>
          {query.trim().length >= 2 ? (
            <div className="flex items-center gap-1 text-caption text-ink-soft">
              <span className="px-1" aria-live="polite">
                {hits === 0 ? 'не найдено' : `${hit + 1} из ${hits}`}
              </span>
              <Button variant="ghost" size="sm" onClick={() => jump(hit - 1)} disabled={hits === 0}>
                ↑
              </Button>
              <Button variant="ghost" size="sm" onClick={() => jump(hit + 1)} disabled={hits === 0}>
                ↓
              </Button>
            </div>
          ) : null}
        </div>
      </div>

      {scanAvailable && pages.data && canonical.length > 0 ? (
        <div className="flex items-center gap-2">
          <ViewSwitch mode={viewMode} onChange={setViewMode} />
        </div>
      ) : null}

      {pages.isPending ? <Spinner label="Загружаю документ…" /> : null}

      {pages.isError ? (
        <div className="space-y-2">
          <ErrorNotice
            error={pages.error}
            title="Документ не загрузился"
            onRetry={() => void pages.refetch()}
          />
          <p className="text-small text-ink-soft">
            Если документ большой, откройте его частями через «Страницы».
          </p>
        </div>
      ) : null}

      {pages.data ? (
        canonical.length === 0 ? (
          <Card>
            <EmptyState
              title={windowed ? 'В этом диапазоне нет страниц' : 'Документ не найден'}
              action={
                windowed ? (
                  <Button variant="secondary" size="sm" onClick={() => open({})}>
                    Показать весь документ
                  </Button>
                ) : undefined
              }
            >
              {windowed
                ? 'Возможно, страницы за пределами документа, или он был обновлён.'
                : 'Ссылка могла устареть: такого документа больше нет.'}
            </EmptyState>
          </Card>
        ) : (
          <ol className="space-y-5">
            {canonical.map(({ page, blocks: pageContent }, index) => (
              <li
                key={page.index}
                id={`page-${page.index}`}
                data-page-index={page.index}
                ref={index === 0 ? firstPageRef : undefined}
                className="page-sheet scroll-mt-16 px-5 py-6 sm:px-8 sm:py-8 md:scroll-mt-28 md:px-[5.5rem]"
              >
                {multiPage ? (
                  <p className="numeric mb-4 border-b border-rule pb-2 font-mono text-caption uppercase tracking-[0.14em] text-ink-faint">
                    {pageLabel(page.index, page.index)}
                  </p>
                ) : null}
                {pageContent.length > 0 ? (
                  <DocumentView
                    blocks={index === 0 ? withoutLeadingTitle(pageContent, title) : pageContent}
                    query={query}
                    mode={viewMode}
                    onModeChange={setViewMode}
                    scan={
                      scanAvailable
                        ? { documentId, page, blockIds: [], defaultMode: 'text' }
                        : undefined
                    }
                  />
                ) : (
                  <p className="text-small text-ink-faint">
                    На этой странице нет распознанного текста — только изображение.
                  </p>
                )}
              </li>
            ))}
          </ol>
        )
      ) : null}
    </div>
  )
}
