import { useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { useChunks, usePages } from '@/api/queries'
import { DocumentView } from '@/components/DocumentView'
import { Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import type { Block } from '@/lib/document'
import { countHits, firstHeading, pageBlocks, parseDocument, trimOverlap } from '@/lib/document'
import {
  chunksLabel,
  documentTitle,
  headingFromText,
  pageLabel,
  pagesLabel,
  sourceInfo,
} from '@/lib/format'
import type { DocumentSearch } from '@/lib/search'
import { intValue } from '@/lib/search'

function humanPage(value: FormDataEntryValue | null): number | undefined {
  const page = intValue(value, { min: 1 })
  return page === undefined ? undefined : page - 1
}

function PageWindowForm({
  from,
  to,
  onSubmit,
}: {
  from?: number
  to?: number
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
    const start = startPage ?? endPage ?? 0
    const end = endPage ?? startPage ?? 0
    onSubmit({ page_from: Math.min(start, end), page_to: Math.max(start, end) })
  }

  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
      <label className="text-xs text-neutral-600">
        со страницы
        <input
          name="from"
          type="number"
          min={1}
          inputMode="numeric"
          defaultValue={from === undefined ? '' : from + 1}
          className="mt-1 block min-h-11 w-24 rounded-md border border-neutral-300 px-2 text-sm"
        />
      </label>
      <label className="text-xs text-neutral-600">
        по страницу
        <input
          name="to"
          type="number"
          min={1}
          inputMode="numeric"
          defaultValue={to === undefined ? '' : to + 1}
          className="mt-1 block min-h-11 w-24 rounded-md border border-neutral-300 px-2 text-sm"
        />
      </label>
      <Button type="submit" size="sm">
        Показать
      </Button>
    </form>
  )
}

export function DocumentScreen() {
  const { documentId } = useParams({ from: '/corpus/$documentId' })
  const search = useSearch({ from: '/corpus/$documentId' })
  const navigate = useNavigate()

  const pages = usePages(documentId, search.page_from, search.page_to)
  // `page_count` says whether the document itself predates the canonical store, not just
  // whether this window happened to be empty: only then is a chunk fallback meaningful.
  const pageCount = pages.data?.page_count ?? 0
  const legacy = pages.data !== undefined && pageCount === 0
  const chunks = useChunks(documentId, search.page_from, search.page_to, legacy)

  const firstPageRef = useRef<HTMLLIElement | null>(null)

  const [query, setQuery] = useState('')
  const [hit, setHit] = useState(0)
  const [pagesOpen, setPagesOpen] = useState(false)

  const windowed = search.page_from !== undefined && search.page_to !== undefined
  const span = windowed ? (search.page_to ?? 0) - (search.page_from ?? 0) : 0

  /**
   * The canonical pages are the document; chunks are the fallback for a corpus ingested
   * before the store kept pages. Both become the same `Block[]`, so the reader and the
   * search counter do not care which one they are looking at.
   */
  const canonical = useMemo(
    () =>
      (pages.data?.pages ?? []).map((page) => ({
        page,
        blocks: pageBlocks(page),
      })),
    [pages.data],
  )

  const legacyChunks = useMemo(() => {
    const list = chunks.data?.chunks ?? []
    return list.map((chunk, index) => ({
      chunk,
      blocks: parseDocument(trimOverlap(list[index - 1]?.text, chunk.text)),
    }))
  }, [chunks.data])

  const blocks = useMemo<Block[]>(
    () =>
      legacy
        ? legacyChunks.flatMap((item) => item.blocks)
        : canonical.flatMap((item) => item.blocks),
    [legacy, legacyChunks, canonical],
  )

  const hits = useMemo(() => countHits(blocks, query), [blocks, query])

  const source = pages.data?.source || chunks.data?.source || ''
  const info = sourceInfo(source, documentId)
  const title =
    firstHeading(canonical.flatMap((item) => item.blocks)) ||
    headingFromText(chunks.data?.chunks[0]?.text ?? '') ||
    documentTitle(source, documentId) ||
    info.title

  const spanPages = legacy
    ? legacyChunks.length
      ? {
          from: Math.min(...legacyChunks.map((item) => item.chunk.page_from)),
          to: Math.max(...legacyChunks.map((item) => item.chunk.page_to)),
        }
      : null
    : canonical.length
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
    const start = Math.max(0, (search.page_from ?? 0) + delta)
    open({ page_from: start, page_to: start + span })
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

  const meta = [
    info.categoryLabel && !title.startsWith(info.categoryLabel) ? info.categoryLabel : null,
    spanPages ? pagesLabel(spanPages.from, spanPages.to) : null,
    legacy && legacyChunks.length ? chunksLabel(legacyChunks.length) : null,
  ]
    .filter(Boolean)
    .join(' · ')

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold tracking-tight" title={title}>
            {title}
          </h1>
          <p className="mt-1 text-xs text-neutral-500">{meta}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {windowed ? (
            <Button variant="secondary" size="sm" onClick={() => open({})}>
              Весь документ
            </Button>
          ) : null}
          <Button variant="ghost" size="sm" onClick={() => setPagesOpen((value) => !value)}>
            {pagesOpen ? 'Скрыть страницы' : 'Страницы'}
          </Button>
        </div>
      </header>

      {pagesOpen ? (
        <Card>
          <div className="px-4 py-3">
            <PageWindowForm
              key={`${search.page_from ?? 'all'}-${search.page_to ?? 'all'}`}
              from={search.page_from}
              to={search.page_to}
              onSubmit={open}
            />
            <p className="mt-2 text-xs text-neutral-500">
              Пустые поля показывают документ целиком. Номера страниц - как в документе.
            </p>
          </div>
        </Card>
      ) : null}

      {windowed ? (
        <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-500">
          <span>Диапазон: {pagesLabel(search.page_from ?? 0, search.page_to ?? 0)}</span>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => shift(-(span + 1))}
            disabled={(search.page_from ?? 0) === 0}
          >
            ← Раньше
          </Button>
          <Button variant="ghost" size="sm" onClick={() => shift(span + 1)}>
            Позже →
          </Button>
        </div>
      ) : null}

      <div className="sticky top-12 z-10 -mx-1 bg-neutral-100/95 px-1 py-2 backdrop-blur">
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
              className="min-h-11 w-full rounded-lg border border-neutral-300 bg-white px-3 text-sm outline-none focus:border-neutral-900"
            />
          </label>
          {query.trim().length >= 2 ? (
            <div className="flex items-center gap-1 text-xs text-neutral-600">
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

      {pages.isPending ? <Spinner label="Загружаю документ…" /> : null}
      {legacy && chunks.isPending ? <Spinner label="Загружаю текст…" /> : null}

      {pages.isError ? (
        <div className="space-y-2">
          <ErrorNotice
            error={pages.error}
            title="Документ не загрузился"
            onRetry={() => void pages.refetch()}
          />
          <p className="text-sm text-neutral-600">
            Слишком широкий запрос API не отдаёт: выберите диапазон страниц.
          </p>
        </div>
      ) : null}

      {legacy && chunks.isError ? (
        <ErrorNotice
          error={chunks.error}
          title="Документ не загрузился"
          onRetry={() => void chunks.refetch()}
        />
      ) : null}

      {!legacy && pages.data ? (
        canonical.length === 0 ? (
          <Card>
            <EmptyState
              title={windowed ? 'В этом диапазоне нет страниц' : 'Документ пуст или не найден'}
              action={
                windowed ? (
                  <Button variant="secondary" size="sm" onClick={() => open({})}>
                    Показать весь документ
                  </Button>
                ) : undefined
              }
            >
              {windowed
                ? 'Возможно, страницы за пределами документа, или он был переиндексирован.'
                : 'Ссылка могла устареть: такого документа в индексе нет.'}
            </EmptyState>
          </Card>
        ) : (
          <ol className="space-y-3">
            {canonical.map(({ page, blocks: pageContent }, index) => (
              <li
                key={page.index}
                id={`page-${page.index}`}
                ref={index === 0 ? firstPageRef : undefined}
                className="scroll-mt-28 rounded-2xl border border-neutral-200 bg-white px-4 py-4 shadow-sm"
              >
                <p className="mb-2 text-xs text-neutral-400">{pageLabel(page.index, page.index)}</p>
                {pageContent.length > 0 ? (
                  <DocumentView blocks={pageContent} query={query} />
                ) : (
                  <p className="text-sm text-neutral-400">
                    На странице только изображения и колонтитулы.
                  </p>
                )}
              </li>
            ))}
          </ol>
        )
      ) : null}

      {legacy && chunks.data ? (
        legacyChunks.length === 0 ? (
          <Card>
            <EmptyState
              title={windowed ? 'В этом диапазоне нет текста' : 'Документ пуст или не найден'}
              action={
                windowed ? (
                  <Button variant="secondary" size="sm" onClick={() => open({})}>
                    Показать весь документ
                  </Button>
                ) : undefined
              }
            >
              {windowed
                ? 'Возможно, страницы за пределами документа, или он был переиндексирован.'
                : 'Ссылка могла устареть: такого документа в индексе нет.'}
            </EmptyState>
          </Card>
        ) : (
          <ol className="space-y-3">
            {legacyChunks.map(({ chunk, blocks: chunkBlocks }) => (
              <li
                key={chunk.chunk_id}
                id={chunk.chunk_id}
                className="scroll-mt-28 rounded-2xl border border-neutral-200 bg-white px-4 py-4 shadow-sm"
              >
                <p className="mb-2 text-xs text-neutral-400">
                  {pageLabel(chunk.page_from, chunk.page_to)}
                </p>
                <DocumentView blocks={chunkBlocks} query={query} />
              </li>
            ))}
          </ol>
        )
      ) : null}
    </div>
  )
}
