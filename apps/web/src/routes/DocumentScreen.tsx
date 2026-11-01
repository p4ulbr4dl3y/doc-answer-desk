import { Link, useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { can, useDeleteDocument, useMe, usePages, useUpdateDocumentMeta } from '@/api/queries'
import { ActionsMenu } from '@/components/ActionsMenu'
import { DocumentView, ViewSwitch } from '@/components/DocumentView'
import { ScanPage } from '@/components/ScanPage'
import type { ViewMode } from '@/components/DocumentView'
import { Button, Card, CloseButton, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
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

function PageMark({ index }: { index: number }) {
  return (
    <p className="numeric mb-4 border-b border-rule pb-2 font-mono text-caption uppercase tracking-[0.14em] text-ink-faint">
      {pageLabel(index, index)}
    </p>
  )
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
  // A split needs the whole width it can get: two narrow columns read worse than one mode
  // at a time, and the outline would take another 14rem from both.
  const comparing = viewMode === 'split'
  const setViewMode = (mode: ViewMode) => setView({ id: documentId, mode })
  const [pagesOpen, setPagesOpen] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const [outlineOpen, setOutlineOpen] = useState(false)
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

  /**
   * A split shows every page twice, once as text and once as a scan, and the two panes
   * scroll on their own. Moving to a page therefore means moving each copy; the text copy
   * is the one that tells us where the reader is, because it is the one they read.
   */
  function pageCards(): HTMLElement[] {
    const seen = new Set<string>()
    return Array.from(document.querySelectorAll<HTMLElement>('[data-page-index]')).filter(
      (card) => {
        const index = card.dataset.pageIndex ?? ''
        if (seen.has(index)) return false
        seen.add(index)
        return true
      },
    )
  }

  function scrollToPage(index: number, behavior: ScrollBehavior = 'smooth') {
    document
      .querySelectorAll<HTMLElement>(`[data-page-index="${index}"]`)
      .forEach((card) => card.scrollIntoView({ block: 'start', behavior }))
  }

  // A citation link points at a page window, which may start far down the document. One
  // frame after the commit the router has stopped scrolling and the first page can be put
  // under the sticky toolbar.
  useEffect(() => {
    if (search.page_from === undefined) return
    const frame = requestAnimationFrame(() => scrollToPage(search.page_from ?? 0, 'auto'))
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

      const cards = pageCards()
      if (cards.length === 0) return
      let current = -1
      cards.forEach((card, index) => {
        if (card.getBoundingClientRect().top <= 120) current = index
      })
      const target = cards[Math.min(cards.length - 1, Math.max(0, current + (forward ? 1 : -1)))]
      if (target?.dataset.pageIndex) scrollToPage(Number(target.dataset.pageIndex))
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [windowed, span, pageCount, search.page_from, search.page_to, documentId, navigate])

  // The heading the OCR read is the document's own name; the upload's title is usually a
  // file name and belongs in the subtitle, where provenance belongs.
  const name = documentName(
    pages.data ?? {
      document_id: documentId,
      title: '',
      source_name: '',
      source: '',
    },
  )
  const heading = pages.data?.heading?.trim() ?? ''
  const title = heading || name

  // A page number is a way to move through a document, not a fact about a one-page one.
  const source = pages.data?.source_name?.trim() ?? ''
  const subtitle = [
    source && source !== title ? source : '',
    multiPage ? pagesLabel(0, pageCount - 1) : '',
  ]
    .filter(Boolean)
    .join(' · ')

  /** The headings the OCR kept: a way into a long document that is not a page number. */
  const outline = useMemo(() => {
    const items = canonical.flatMap(({ blocks: pageContent }) =>
      pageContent.flatMap((block) =>
        block.kind === 'heading' && block.id && block.text.trim().length > 0
          ? [{ id: block.id, text: block.text.trim() }]
          : [],
      ),
    )
    const normalize = (value: string) =>
      value.replace(/\s+/g, ' ').trim().toLocaleLowerCase('ru-RU')
    return items.length > 0 && normalize(items[0]?.text ?? '') === normalize(title)
      ? items.slice(1)
      : items
  }, [canonical, title])

  function jumpToBlock(id: string) {
    // The outline closes in the same click; scrolling after that commit lands on the heading
    // instead of where the open panel used to push it.
    requestAnimationFrame(() => {
      document.getElementById(`block-${id}`)?.scrollIntoView({ block: 'start', behavior: 'smooth' })
    })
  }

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
    <div className="mx-auto w-full max-w-6xl space-y-4">
      <header className="relative space-y-3 border-b border-rule pb-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Link
            to="/corpus"
            search={{ limit: CORPUS_PAGE_SIZE }}
            className="inline-flex min-h-11 items-center gap-1 text-caption text-ink-soft transition-colors hover:text-ink md:min-h-6"
          >
            <span aria-hidden="true">←</span> Документы
          </Link>
          <div className="flex items-center gap-1">
            <Button
              variant="ghost"
              size="sm"
              aria-expanded={searchOpen}
              aria-label="Найти в документе"
              onClick={() => {
                setSearchOpen((open) => !open)
                if (searchOpen) setQuery('')
              }}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinecap="round"
                className="size-4"
                aria-hidden="true"
              >
                <circle cx="11" cy="11" r="6.5" />
                <path d="m16 16 4.5 4.5" />
              </svg>
              <span className="hidden sm:inline">Найти</span>
            </Button>
            {outline.length > 1 ? (
              <Button
                variant="ghost"
                size="sm"
                aria-expanded={outlineOpen}
                aria-label="Содержание"
                onClick={() => {
                  setPagesOpen(false)
                  setOutlineOpen((open) => !open)
                }}
                className={comparing ? '' : 'xl:hidden'}
              >
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.6"
                  strokeLinecap="round"
                  className="size-4"
                  aria-hidden="true"
                >
                  <path d="M4 6h16M4 12h16M4 18h10" />
                </svg>
                <span className="hidden sm:inline">Содержание</span>
              </Button>
            ) : null}
            {multiPage ? (
              <Button
                ref={pagesButtonRef}
                variant="ghost"
                size="sm"
                aria-expanded={pagesOpen}
                onClick={() => {
                  setOutlineOpen(false)
                  setPagesOpen((value) => !value)
                }}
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
            <ActionsMenu
              label="Действия с документом"
              items={[
                { label: 'Печать', onSelect: () => window.print() },
                ...(allowed
                  ? [
                      {
                        label: 'Переименовать',
                        onSelect: () => {
                          setDraft(name)
                          setRenaming(true)
                        },
                      },
                      {
                        label: 'Удалить документ',
                        danger: true,
                        onSelect: () => setConfirmDelete(true),
                      },
                    ]
                  : []),
              ]}
            />
          </div>
        </div>

        <div className="min-w-0">
          <h1 className="break-words font-serif text-heading tracking-[-0.01em] text-ink sm:text-display">
            {title}
          </h1>
          {subtitle ? (
            <p className="mt-1 truncate text-caption text-ink-faint" title={subtitle}>
              {subtitle}
            </p>
          ) : null}
        </div>

        {pagesOpen && multiPage ? (
          <div
            ref={pagesRef}
            className="max-h-[70dvh] overflow-y-auto rounded-panel border border-rule bg-sheet p-3 md:absolute md:right-0 md:top-full md:z-20 md:mt-2 md:w-80 md:border-rule-strong md:shadow-pop"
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

        {outlineOpen && outline.length > 1 ? (
          <>
            <div
              aria-hidden="true"
              className="fixed inset-0 z-10"
              onClick={() => setOutlineOpen(false)}
            />
            <div
              className={`absolute inset-x-0 top-full z-20 mt-2 max-h-[60dvh] overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-2 shadow-pop ${
                comparing ? '' : 'xl:hidden'
              }`}
            >
              <p className="mb-1 px-2 text-caption uppercase tracking-[0.12em] text-ink-faint">
                Содержание
              </p>
              <ul>
                {outline.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setOutlineOpen(false)
                        jumpToBlock(item.id)
                      }}
                      className="flex min-h-11 w-full items-center rounded-control px-2 text-left text-small text-ink transition-colors hover:bg-paper md:min-h-9"
                    >
                      <span className="truncate">{item.text}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          </>
        ) : null}

        {renaming ? (
          <form
            className="flex flex-wrap items-center gap-2"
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
          <div className="flex flex-wrap items-center gap-2">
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
      </header>

      {rename.isError ? <ErrorNotice error={rename.error} title="Название не сохранилось" /> : null}
      {remove.isError ? <ErrorNotice error={remove.error} title="Документ не удалился" /> : null}

      {searchOpen ? (
        <div className="sticky top-[env(safe-area-inset-top)] z-10 -mx-1 bg-paper/95 px-1 py-2 backdrop-blur md:top-14">
          <div className="flex flex-wrap items-center gap-2">
            <label className="min-w-0 flex-1">
              <span className="sr-only">Найти в документе</span>
              <input
                autoFocus
                type="search"
                value={query}
                onChange={(event) => {
                  setHit(0)
                  setQuery(event.target.value)
                }}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') {
                    setSearchOpen(false)
                    setQuery('')
                  }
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
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => jump(hit - 1)}
                  disabled={hits === 0}
                >
                  ↑
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => jump(hit + 1)}
                  disabled={hits === 0}
                >
                  ↓
                </Button>
              </div>
            ) : null}
            <CloseButton
              label="Закрыть поиск"
              onClick={() => {
                setSearchOpen(false)
                setQuery('')
              }}
            />
          </div>
        </div>
      ) : null}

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

      {scanAvailable && canonical.length > 0 ? (
        <ViewSwitch mode={viewMode} onChange={setViewMode} />
      ) : null}

      <div className="flex items-start gap-8">
        <div className="min-w-0 flex-1 space-y-4">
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
            ) : comparing ? (
              <div
                aria-label="Сравнение текста и скана"
                className="fixed inset-0 z-40 flex flex-col overscroll-none bg-paper lg:static lg:z-auto lg:grid lg:grid-cols-2 lg:gap-3 lg:bg-transparent"
              >
                <div className="flex items-center gap-2 border-b border-rule px-3 pb-2 pt-[calc(env(safe-area-inset-top)+0.5rem)] lg:hidden">
                  <p className="min-w-0 flex-1 truncate text-small font-medium text-ink">
                    {title}
                    <span className="text-ink-faint"> · сравнение</span>
                  </p>
                  <CloseButton label="Выйти из сравнения" onClick={() => setViewMode('text')} />
                </div>
                {/* `none`, not `contain`: iOS still rubber-bands the pane itself, and the
                    bounce opens a gap between the sheet and the pane edge. */}
                <div
                  data-pane="text"
                  className="mb-2 min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-none border-b border-rule-strong p-3 lg:col-start-1 lg:mb-0 lg:h-[70dvh] lg:flex-none lg:border-b-0 lg:p-0 lg:pr-1"
                >
                  {canonical.map(({ page, blocks: pageContent }, index) => (
                    <section
                      key={page.index}
                      id={`text-page-${page.index}`}
                      data-page-index={page.index}
                      className="page-sheet scroll-mt-16 px-4 py-5 sm:px-6 sm:py-7"
                    >
                      {multiPage ? <PageMark index={page.index} /> : null}
                      {pageContent.length > 0 ? (
                        <DocumentView
                          blocks={
                            index === 0 ? withoutLeadingTitle(pageContent, title) : pageContent
                          }
                          query={query}
                          mode="text"
                        />
                      ) : (
                        <p className="text-small text-ink-faint">
                          На этой странице нет распознанного текста — только изображение.
                        </p>
                      )}
                    </section>
                  ))}
                </div>
                <div
                  data-pane="scan"
                  className="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-none p-3 pb-[calc(env(safe-area-inset-bottom)+0.75rem)] lg:col-start-2 lg:h-[70dvh] lg:flex-none lg:p-0 lg:pl-1"
                >
                  {canonical.map(({ page }) => (
                    <section
                      key={page.index}
                      id={`scan-page-${page.index}`}
                      data-page-index={page.index}
                      className="page-sheet scroll-mt-16 px-3 py-4"
                    >
                      {multiPage ? <PageMark index={page.index} /> : null}
                      <ScanPage documentId={documentId} page={page} expandable flat />
                    </section>
                  ))}
                </div>
              </div>
            ) : (
              <ol className="mx-auto w-full max-w-[52rem] space-y-5">
                {canonical.map(({ page, blocks: pageContent }, index) => (
                  <li
                    key={page.index}
                    id={`page-${page.index}`}
                    data-page-index={page.index}
                    className="page-sheet scroll-mt-16 px-4 py-5 sm:px-8 sm:py-8 md:scroll-mt-28 md:px-12"
                  >
                    {multiPage ? <PageMark index={page.index} /> : null}
                    {pageContent.length > 0 ? (
                      <DocumentView
                        blocks={index === 0 ? withoutLeadingTitle(pageContent, title) : pageContent}
                        query={query}
                        mode={viewMode}
                        onModeChange={setViewMode}
                        scan={
                          scanAvailable
                            ? {
                                documentId,
                                page,
                                blockIds: [],
                                defaultMode: 'text',
                                expandable: true,
                                flat: true,
                              }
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

        {outline.length > 1 && !comparing ? (
          <nav aria-label="Содержание" className="sticky top-24 hidden w-56 shrink-0 xl:block">
            <p className="mb-2 text-caption uppercase tracking-[0.12em] text-ink-faint">
              Содержание
            </p>
            <ul className="space-y-0.5 border-l border-rule">
              {outline.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => jumpToBlock(item.id)}
                    className="-ml-px block w-full border-l border-transparent py-1 pl-3 pr-1 text-left text-caption leading-5 text-ink-soft transition-colors hover:border-ink hover:text-ink"
                  >
                    {item.text}
                  </button>
                </li>
              ))}
            </ul>
          </nav>
        ) : null}
      </div>
    </div>
  )
}
