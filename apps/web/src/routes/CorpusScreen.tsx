import { useNavigate, useSearch } from '@tanstack/react-router'
import { useCallback, useDeferredValue, useMemo, useState } from 'react'

import {
  can,
  documentsOf,
  useCorpusIndex,
  useDeleteDocument,
  useMe,
  useUpdateDocumentMeta,
} from '@/api/queries'
import { ConfirmInline } from '@/components/ConfirmInline'
import { DocumentRow } from '@/components/DocumentRow'
import { Button, Checkbox, EmptyState, ErrorNotice, PageHeader, Select } from '@/components/ui'
import {
  encodeTag,
  filterDocuments,
  hasTag,
  isFiltering,
  originFacets,
  originLabel,
  parseTag,
  tagFacets,
  tagLabel,
  toggleOrigin,
  toggleTag,
} from '@/lib/corpus'
import type { CorpusFilters, OriginKey, Tag } from '@/lib/corpus'
import {
  collidingNames,
  corpusPages,
  documentName,
  documentsLabel,
  elideUnderNames,
  fileLabel,
} from '@/lib/format'
import { CORPUS_PAGE_SIZE, CORPUS_SORTS } from '@/lib/search'
import type { CorpusSortOption } from '@/lib/search'
import { useChromeInset } from '@/hooks/useChromeInset'
import { usePageTitle } from '@/hooks/usePageTitle'

const SORTS: Record<CorpusSortOption, string> = {
  title: 'По названию',
  pages: 'По числу страниц',
}

/** What a bulk action is doing, so a loop of requests is not a frozen screen. */
type Progress = { done: number; total: number }

export function CorpusScreen() {
  usePageTitle('Документы')
  const me = useMe()
  const navigate = useNavigate()
  const search = useSearch({ from: '/corpus' })
  const meta = useUpdateDocumentMeta()
  const remove = useDeleteDocument()

  const [query, setQuery] = useState('')
  // Ordering lives in the URL with the filters: a link that names a corpus page has to
  // mean the same list to the person who opens it.
  const sort = search.sort ?? 'title'
  // Selection is deliberately not in the URL: narrowing the list must not drop what the
  // reader already picked from another filter.
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [tagKey, setTagKey] = useState('')
  const [tagValue, setTagValue] = useState('')
  const [progress, setProgress] = useState<Progress | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [tagsOpen, setTagsOpen] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const inset = useChromeInset()

  // The server does the search; a deferred value keeps typing responsive without
  // inventing a debounce timer or searching only the pages already on screen.
  const needle = useDeferredValue(query.trim())
  const index = useCorpusIndex(needle, sort, search.limit)

  const documents = useMemo(() => documentsOf(index.data), [index.data])
  const total = index.data?.pages[0]?.total ?? 0

  const origins = useMemo(() => (search.origins ?? []) as OriginKey[], [search.origins])
  const tags = useMemo(
    () => (search.tags ?? []).map(parseTag).filter((tag): tag is Tag => tag !== null),
    [search.tags],
  )
  const filters = useMemo<CorpusFilters>(() => ({ origins, tags }), [origins, tags])
  const filtering = isFiltering(filters)

  const shown = useMemo(() => filterDocuments(documents, filters), [documents, filters])
  // Six documents in this corpus are titled "ПРИКАЗЫВАЮ:" and three "ПУБЛИЧНАЯ ОФЕРТА";
  // there the file name is the only thing that tells one row from another. Everywhere else
  // it is the ingest's key printed under a name that already said it. The picker obeys the
  // same rule, so both surfaces name a document the same way.
  const colliding = useMemo(
    () => collidingNames(shown.map((document) => documentName(document))),
    [shown],
  )
  // The file name is the difference between twins, and the part they share is printed — and
  // cut — once per twin. The list is the only place that sees both, so it hands each row the
  // part that differs and nothing else.
  const sourceLabels = useMemo(
    () =>
      elideUnderNames(
        shown
          .filter((document) => colliding.has(documentName(document)))
          .map((document) => {
            const name = documentName(document)
            const file = fileLabel(document.source_name || document.source)
            return { id: document.document_id, name, label: file === name ? '' : file }
          })
          .filter((row) => row.label.length > 0),
      ),
    [colliding, shown],
  )
  const tagOptions = useMemo(() => tagFacets(documents), [documents])
  // One origin is not a choice. The chips appear the day a corpus mixes uploads with a
  // connector or a folder, and never before — a filter that cannot change the list is noise.
  const originOptions = useMemo(() => originFacets(documents), [documents])
  const selectedIds = useMemo(
    () => documents.filter((doc) => selected.has(doc.document_id)).map((doc) => doc.document_id),
    [documents, selected],
  )
  const selectedShown = useMemo(
    () => shown.filter((doc) => selected.has(doc.document_id)).length,
    [shown, selected],
  )
  const allShownSelected = shown.length > 0 && selectedShown === shown.length
  const partlySelected = selectedShown > 0 && !allShownSelected

  // A page count is a sum, and a sum over pages nobody loaded is a guess. The number
  // appears only when the whole corpus is on screen; the footer already says "50 из 100".
  const whole = total > 0 && documents.length === total
  const scope = filtering ? shown : documents
  const pages = whole ? corpusPages(scope, scope.length) : null

  // Filters and facet counts run over the pages already loaded. While the server still has
  // another page, neither the count on a chip nor the count under the heading describes the
  // whole corpus, so neither is printed as if it did.
  const hasMore = Boolean(index.hasNextPage) || documents.length < total

  // The head of the list names its scope: the whole corpus, the count behind the search,
  // or what the filters left. While loading it can only name the screen — the count is not
  // known yet, and a number that appears later moves the list under the reader's eyes. The
  // page header already says «Документы»; saying it again here was a second h1/h2.
  const heading =
    index.isPending || index.isError
      ? null
      : filtering
        ? hasMore
          ? `Найдено: ${documentsLabel(shown.length)} из загруженных`
          : `Найдено: ${documentsLabel(shown.length)}`
        : needle && total > 0
          ? `Найдено: ${documentsLabel(total)}`
          : documentsLabel(total)

  const canEdit = can(me.data, 'ingest')
  const busy = progress !== null

  function narrow(patch: { origins?: string[]; tags?: string[] }) {
    void navigate({
      to: '/corpus',
      search: (prev) => ({ ...prev, limit: prev.limit ?? CORPUS_PAGE_SIZE, ...patch }),
      replace: true,
    })
  }

  function applyTag(tag: Tag) {
    const next = toggleTag(tags, tag)
    narrow({ tags: next.length > 0 ? next.map(encodeTag) : undefined })
  }

  function applyOrigin(origin: OriginKey) {
    const next = toggleOrigin(origins, origin)
    narrow({ origins: next.length > 0 ? next : undefined })
  }

  function clearFilters() {
    narrow({ origins: undefined, tags: undefined })
  }

  function applySort(value: CorpusSortOption) {
    void navigate({
      to: '/corpus',
      search: (prev) => ({
        ...prev,
        limit: prev.limit ?? CORPUS_PAGE_SIZE,
        sort: value === 'title' ? undefined : value,
      }),
      replace: true,
    })
  }

  const toggleSelection = useCallback((documentId: string, on: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (on) next.add(documentId)
      else next.delete(documentId)
      return next
    })
  }, [])

  function toggleAll() {
    setSelected((prev) => {
      const next = new Set(prev)
      for (const doc of shown) {
        if (allShownSelected) next.delete(doc.document_id)
        else next.add(doc.document_id)
      }
      return next
    })
  }

  function askSelected() {
    if (selectedIds.length === 0) return
    void navigate({
      to: '/',
      search: (prev) => ({ ...prev, docs: selectedIds, strict: true }),
    })
  }

  async function assignTag() {
    const key = tagKey.trim()
    const value = tagValue.trim()
    if (!key || selectedIds.length === 0 || busy) return
    setActionError(null)
    setProgress({ done: 0, total: selectedIds.length })
    try {
      // One request per document: the API edits one row, and a loop shows real progress
      // instead of a batch endpoint nobody else needs yet.
      for (const [done, documentId] of selectedIds.entries()) {
        await meta.mutateAsync({ documentId, attrs: { [key]: value } })
        setProgress({ done: done + 1, total: selectedIds.length })
      }
      setTagKey('')
      setTagValue('')
      setSelected(new Set())
      setTagsOpen(false)
    } catch {
      setActionError('Тег не назначился. Попробуйте ещё раз.')
    } finally {
      setProgress(null)
    }
  }

  async function deleteSelected() {
    if (selectedIds.length === 0 || busy) return
    setActionError(null)
    setProgress({ done: 0, total: selectedIds.length })
    try {
      for (const [done, documentId] of selectedIds.entries()) {
        await remove.mutateAsync(documentId)
        setProgress({ done: done + 1, total: selectedIds.length })
      }
      setSelected(new Set())
    } catch {
      setActionError('Не всё удалилось. Попробуйте ещё раз.')
    } finally {
      setProgress(null)
      setConfirmDelete(false)
    }
  }

  return (
    // One centred column, the width a list is read at: the name, the file and the pencil
    // were spread over 1240px, so a row was mostly a walk back from its own control to its
    // own words. 48rem is the list's width (the search screen sits at the measure, 38rem:
    // a fragment is read, a document is scanned by name).
    <div className="mx-auto w-full max-w-3xl space-y-5">
      {/* No "Загрузить" here: the «Загрузка» tab leads to the same place and is always on
          screen, so a header button was a second name for one destination. An action does
          appear on an empty list, where there is nothing else to click. */}
      <PageHeader title="Документы" />

      {/*
        One row at every width: the search field and the order share it, so the first
        document is 44px higher on a phone than it was when the select wrapped below.
      */}
      <div className="flex items-center gap-2">
        <label className="min-w-0 flex-1 basis-40">
          <span className="sr-only">Найти документ</span>
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Название или файл"
            className="field"
          />
        </label>
        <Select
          value={sort}
          onChange={(value) => applySort(value as CorpusSortOption)}
          label="Сортировка"
          className="min-w-36 shrink-0"
          options={CORPUS_SORTS.map((key) => ({ value: key, label: SORTS[key] }))}
        />
      </div>

      {originOptions.length > 1 || tagOptions.length > 0 || filtering ? (
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Фильтры">
          {originOptions.map((facet) => {
            const active = origins.includes(facet.origin)
            return (
              <button
                key={facet.origin}
                type="button"
                aria-pressed={active}
                onClick={() => applyOrigin(facet.origin)}
                className={chipClass(active)}
              >
                {originLabel(facet.origin)}
                {!hasMore ? (
                  <span
                    className={`numeric ml-1.5 font-mono ${active ? 'text-sheet/70' : 'text-ink-faint'}`}
                  >
                    {facet.count}
                  </span>
                ) : null}
              </button>
            )
          })}
          {tagOptions.length > 0 ? <span className="rule-label">Теги</span> : null}
          {tagOptions.map((facet) => {
            const active = hasTag(tags, facet)
            return (
              <button
                key={`${facet.key}=${facet.value}`}
                type="button"
                aria-pressed={active}
                onClick={() => applyTag(facet)}
                className={chipClass(active)}
              >
                {tagLabel(facet)}
                {!hasMore ? (
                  <span
                    className={`numeric ml-1.5 font-mono ${active ? 'text-sheet/70' : 'text-ink-faint'}`}
                  >
                    {facet.count}
                  </span>
                ) : null}
              </button>
            )
          })}
          {filtering ? (
            <Button variant="ghost" size="sm" onClick={clearFilters}>
              Сбросить фильтры
            </Button>
          ) : null}
        </div>
      ) : null}

      {/*
        Selection follows the reader: the bar sticks to the top of the viewport while the
        list scrolls, so the action is reachable from a row far below the first one. On a
        phone the bar sits at the very top, above the system inset.
      */}
      {selectedIds.length > 0 ? (
        <div
          // Under the chrome that is actually there: 57px on a desktop, nothing on a phone
          // where the header is hidden, plus the notch. A constant of 64px left a band of
          // rows sliding through the gap above the bar.
          style={{ top: `calc(${inset}px + env(safe-area-inset-top))` }}
          className="sticky z-20 rounded-panel border border-rule-strong bg-sheet px-3 py-2 shadow-pop"
        >
          {/*
            What is selected on the left, what can be done with it on the right: one
            edge per question. The destructive action is the second step of a two-step
            confirm, so it can stand next to the primary without a separator between them.
          */}
          <div
            className="flex flex-wrap items-center gap-x-2 gap-y-1.5"
            onKeyDown={(event) => {
              if (event.key === 'Escape' && tagsOpen) setTagsOpen(false)
            }}
          >
            <p className="text-small font-medium text-ink">
              Выбрано: <span className="numeric">{documentsLabel(selectedIds.length)}</span>
            </p>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setSelected(new Set())
                setTagsOpen(false)
                setConfirmDelete(false)
              }}
              disabled={busy}
            >
              Снять выбор
            </Button>

            {confirmDelete ? (
              <div className="flex w-full flex-wrap items-center gap-2 md:ml-auto md:w-auto">
                <p className="text-caption text-ink-soft">
                  Удалить <span className="numeric">{selectedIds.length}</span> без возврата?
                </p>
                <ConfirmInline
                  actionLabel="Да, удалить"
                  busyLabel="Удаляю…"
                  busy={busy}
                  onCancel={() => setConfirmDelete(false)}
                  onConfirm={() => void deleteSelected()}
                  className="max-md:w-full"
                />
              </div>
            ) : (
              <div className="ml-auto flex items-center gap-2 max-md:w-full">
                {canEdit ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    aria-expanded={tagsOpen}
                    onClick={() => {
                      setTagsOpen((open) => !open)
                      // Two intents never share the bar: a delete confirm is not a place
                      // to type a tag.
                      setConfirmDelete(false)
                    }}
                    disabled={busy}
                    // Open is the same step the rows take, not the page ground: a pressed
                    // control painted with `bg-paper` digs a hole in the card in the dark theme.
                    className={tagsOpen ? 'bg-rule/60 text-ink' : ''}
                  >
                    Теги
                  </Button>
                ) : null}
                {canEdit ? (
                  <Button
                    variant="quietDanger"
                    size="sm"
                    onClick={() => {
                      setConfirmDelete(true)
                      setTagsOpen(false)
                    }}
                    disabled={busy}
                  >
                    Удалить
                  </Button>
                ) : null}
                <Button size="sm" onClick={askSelected} disabled={busy} className="max-md:flex-1">
                  Спросить по выбранным
                </Button>
              </div>
            )}
          </div>

          {/*
            A form, not a caption: every field gets its label above it and its own line,
            and the row is as wide as its controls — nothing stretches into the empty
            half of the bar.
          */}
          {canEdit && tagsOpen ? (
            <form
              className="mt-2 flex flex-wrap items-end gap-2 border-t border-rule pt-2"
              onSubmit={(event) => {
                event.preventDefault()
                void assignTag()
              }}
            >
              <label className="block w-full text-caption text-ink-soft md:w-40">
                Тег
                <input
                  autoFocus
                  value={tagKey}
                  onChange={(event) => setTagKey(event.target.value)}
                  placeholder="коллекция"
                  maxLength={64}
                  className="field mt-1 block w-full"
                />
              </label>
              <label className="block w-full text-caption text-ink-soft md:w-40">
                Значение
                <input
                  value={tagValue}
                  onChange={(event) => setTagValue(event.target.value)}
                  placeholder="2026"
                  maxLength={64}
                  className="field mt-1 block w-full"
                />
              </label>
              <Button
                type="submit"
                variant="secondary"
                size="sm"
                disabled={busy || !tagKey.trim()}
                className="max-md:w-full"
              >
                Назначить
              </Button>
            </form>
          ) : null}

          {progress ? (
            <p role="status" className="numeric font-mono text-caption text-ink-faint">
              Обработка {progress.done} из {progress.total}
            </p>
          ) : null}
          {actionError ? (
            <p role="alert" className="text-caption text-rust">
              {actionError}
            </p>
          ) : null}
        </div>
      ) : null}

      {/*
        An empty list is not a card. A card is a surface for something to be in: with nothing
        to be in it, a border, a heading row and a centred sentence under a left-aligned
        heading is furniture, and the heading would be the second statement of the verdict
        the sentence already gives. So the verdict stands on the page, where the search
        screen's emptiness stands too.
      */}
      {!index.isPending && !index.isError && shown.length === 0 && !hasMore ? (
        filtering ? (
          <EmptyState title="Под фильтр ничего не подошло">
            Попробуйте другой тег или снимите фильтры.
          </EmptyState>
        ) : needle ? (
          <EmptyState
            title="Ничего не нашлось"
            action={
              <Button variant="secondary" size="sm" onClick={() => setQuery('')}>
                Сбросить поиск
              </Button>
            }
          >
            Попробуйте другое слово.
          </EmptyState>
        ) : (
          <EmptyState
            title="Документов пока нет"
            // Only a reader who may upload is invited to: everyone else would land on
            // «Загрузка недоступна».
            action={
              canEdit ? (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void navigate({ to: '/queue' })}
                >
                  Загрузить
                </Button>
              ) : undefined
            }
          >
            Подойдут PDF, PNG и JPEG.
          </EmptyState>
        )
      ) : null}

      {/*
        The list is its own table: the select-all box sits in the checkbox column it
        controls, and the count sits where the titles start, so the two edges of the list
        line up with the rows under them.
      */}
      {index.isPending || index.isError || shown.length > 0 || hasMore ? (
        <section className="rounded-panel border border-rule bg-sheet">
          <header className="flex items-center gap-3 border-b border-rule px-4 py-2.5">
            {shown.length > 0 ? (
              <label
                title="Выбрать все на этой странице"
                className="flex size-11 shrink-0 items-center justify-center"
              >
                <Checkbox
                  checked={allShownSelected}
                  onChange={toggleAll}
                  indeterminate={partlySelected}
                />
                <span className="sr-only">Выбрать все на этой странице</span>
              </label>
            ) : null}
            {heading ? (
              <h2
                title={heading}
                className="min-w-0 flex-1 truncate text-small font-medium tracking-tight text-ink"
              >
                {heading}
              </h2>
            ) : (
              <span className="flex-1" />
            )}
            {pages ? (
              <span className="numeric shrink-0 font-mono text-caption text-ink-faint">
                {pages}
              </span>
            ) : null}
          </header>

          {index.isPending ? <ListSkeleton /> : null}

          {index.isError ? (
            <div className="px-4 py-4">
              <ErrorNotice
                error={index.error}
                title="Список не загрузился"
                onRetry={() => void index.refetch()}
              />
            </div>
          ) : null}

          {/* Keyboard only, and only when the list is long enough to be a maze. */}
          {shown.length > 4 ? (
            <a
              href="#corpus-end"
              className="sr-only focus:not-sr-only focus:mx-4 focus:mt-2 focus:inline-block focus:text-small focus:text-ink focus:underline focus:decoration-marker focus:decoration-2 focus:underline-offset-4"
            >
              В конец списка
            </a>
          ) : null}

          <ul className="divide-y divide-rule">
            {shown.map((document) => (
              <DocumentRow
                key={document.document_id}
                document={document}
                selected={selected.has(document.document_id)}
                onSelect={toggleSelection}
                activeTags={tags}
                showSource={colliding.has(documentName(document))}
                sourceLabel={sourceLabels.get(document.document_id)}
                onRename={async (documentId, title) => {
                  await meta.mutateAsync({ documentId, title })
                }}
                onFilterTag={applyTag}
                canRename={canEdit}
              />
            ))}
          </ul>

          {/* The skip link above lands here, whether or not there is another page. */}
          <div id="corpus-end" />

          {hasMore ? (
            <footer className="flex items-center justify-end border-t border-rule px-4 py-2">
              <Button
                variant="ghost"
                size="sm"
                className="-mr-3 numeric md:-mr-2.5"
                onClick={() => void index.fetchNextPage()}
                disabled={index.isFetchingNextPage}
              >
                {index.isFetchingNextPage
                  ? 'Загружаю…'
                  : // With a filter, the remainder is not the number of matches: those
                    // are counted as pages arrive, and the footer says only that more
                    // can be loaded.
                    filtering
                    ? 'Показать ещё'
                    : `Показать ещё (${total - documents.length})`}
              </Button>
            </footer>
          ) : null}
        </section>
      ) : null}
    </div>
  )
}

/**
 * The shape of the list that is coming, at its own pitch: two bars per row, the same
 * 73px rows, the same 16px inset. The page then grows downward instead of jumping when
 * the answer lands. Flat bars, no shimmer: a gradient here reads as a loading screen.
 */
function ListSkeleton() {
  return (
    <ul aria-hidden="true" className="divide-y divide-rule">
      {Array.from({ length: 6 }, (_, index) => (
        <li key={index} className="flex items-start gap-3 px-4 py-3.5">
          <span className="flex size-11 shrink-0 items-start justify-center pt-1">
            <span className="size-5 rounded-control bg-rule/60" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="h-5 w-[min(100%,20rem)] rounded-control bg-rule/60" />
            <div className="mt-1 h-4 w-[min(100%,28rem)] rounded-control bg-rule/40" />
          </div>
        </li>
      ))}
    </ul>
  )
}

function chipClass(active: boolean): string {
  return `min-h-11 rounded-control border px-2.5 py-1 font-mono text-caption transition-colors duration-150 ease-out-quick md:min-h-9 ${
    active
      ? 'border-ink bg-ink text-sheet'
      : 'border-rule bg-sheet text-ink-soft can-hover:border-ink-faint can-hover:text-ink'
  }`
}
