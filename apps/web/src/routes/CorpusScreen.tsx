import { useNavigate, useSearch, Link } from '@tanstack/react-router'
import { useCallback, useDeferredValue, useMemo, useState } from 'react'

import {
  can,
  documentsOf,
  useCorpusIndex,
  useDeleteDocument,
  useMe,
  useUpdateDocumentMeta,
} from '@/api/queries'
import { DocumentRow } from '@/components/DocumentRow'
import { Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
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
import type { CorpusFilters, Origin, Tag } from '@/lib/corpus'
import { documentsLabel } from '@/lib/format'

type Sort = 'title' | 'pages' | 'chunks'

const SORTS: Record<Sort, string> = {
  title: 'по названию',
  pages: 'по числу страниц',
  chunks: 'по числу фрагментов',
}

const PAGE_SIZE = 50

/** What a bulk action is doing, so a loop of requests is not a frozen screen. */
type Progress = { done: number; total: number }

export function CorpusScreen() {
  const me = useMe()
  const navigate = useNavigate()
  const search = useSearch({ from: '/corpus' })
  const meta = useUpdateDocumentMeta()
  const remove = useDeleteDocument()

  const [query, setQuery] = useState('')
  const [sort, setSort] = useState<Sort>('title')
  // Selection is deliberately not in the URL: narrowing the list must not drop what the
  // reader already picked from another filter.
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [tagKey, setTagKey] = useState('')
  const [tagValue, setTagValue] = useState('')
  const [progress, setProgress] = useState<Progress | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  // The server does the search; a deferred value keeps typing responsive without
  // inventing a debounce timer or searching only the pages already on screen.
  const needle = useDeferredValue(query.trim())
  const index = useCorpusIndex(needle, sort, PAGE_SIZE)

  const documents = useMemo(() => documentsOf(index.data), [index.data])
  const total = index.data?.pages[0]?.total ?? 0

  const origins = useMemo(() => (search.origins ?? []) as Origin[], [search.origins])
  const tags = useMemo(
    () => (search.tags ?? []).map(parseTag).filter((tag): tag is Tag => tag !== null),
    [search.tags],
  )
  const filters = useMemo<CorpusFilters>(() => ({ origins, tags }), [origins, tags])
  const filtering = isFiltering(filters)

  const shown = useMemo(() => filterDocuments(documents, filters), [documents, filters])
  const originOptions = useMemo(() => originFacets(documents), [documents])
  const tagOptions = useMemo(() => tagFacets(documents), [documents])
  const selectedIds = useMemo(
    () => documents.filter((doc) => selected.has(doc.document_id)).map((doc) => doc.document_id),
    [documents, selected],
  )
  const allShownSelected = shown.length > 0 && shown.every((doc) => selected.has(doc.document_id))

  const canEdit = can(me.data, 'ingest')
  const busy = progress !== null

  function narrow(patch: { origins?: string[]; tags?: string[] }) {
    // A new filter invalidates the cursor, so the next page starts from the beginning.
    void navigate({
      to: '/corpus',
      search: (prev) => ({
        ...prev,
        limit: prev.limit ?? PAGE_SIZE,
        after: undefined,
        ...patch,
      }),
      replace: true,
    })
  }

  function applyOrigin(origin: Origin) {
    const next = toggleOrigin(origins, origin)
    narrow({ origins: next.length > 0 ? next : undefined })
  }

  function applyTag(tag: Tag) {
    const next = toggleTag(tags, tag)
    narrow({ tags: next.length > 0 ? next.map(encodeTag) : undefined })
  }

  function clearFilters() {
    narrow({ origins: undefined, tags: undefined })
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
    <div className="space-y-5">
      <header className="border-b border-rule pb-5">
        <h1 className="font-serif text-[26px] leading-8 tracking-[-0.01em] text-ink sm:text-[30px]">
          Документы
        </h1>
        <p className="mt-1.5 max-w-lg text-[13.5px] leading-6 text-ink-soft">
          Документы, по которым отвечает ассистент.
        </p>
      </header>

      <div className="flex flex-wrap items-center gap-2">
        <label className="min-w-0 flex-1 basis-64">
          <span className="sr-only">Найти документ</span>
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Название или файл"
            className="min-h-11 w-full rounded-control border border-rule-strong bg-sheet px-3 text-[16px] text-ink outline-none md:text-[14px] placeholder:text-ink-faint focus:border-ink"
          />
        </label>
        <label>
          <span className="sr-only">Сортировка</span>
          <select
            value={sort}
            onChange={(event) => setSort(event.target.value as Sort)}
            className="min-h-11 rounded-control border border-rule-strong bg-sheet px-2 text-[16px] text-ink outline-none focus:border-ink md:text-[13px]"
          >
            {(Object.keys(SORTS) as Sort[]).map((key) => (
              <option key={key} value={key}>
                {SORTS[key]}
              </option>
            ))}
          </select>
        </label>
      </div>

      {originOptions.length > 0 || tagOptions.length > 0 || filtering ? (
        <div className="space-y-2" role="group" aria-label="Фильтры">
          {originOptions.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="rule-label">Откуда</span>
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
                    {originLabel(facet.origin)} · {facet.count}
                  </button>
                )
              })}
            </div>
          ) : null}
          {tagOptions.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="rule-label">Теги</span>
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
                    {tagLabel(facet)} · {facet.count}
                  </button>
                )
              })}
            </div>
          ) : null}
          {filtering ? (
            <Button variant="ghost" size="sm" onClick={clearFilters}>
              Сбросить фильтры
            </Button>
          ) : null}
        </div>
      ) : null}

      {selectedIds.length > 0 ? (
        <Card>
          <div className="space-y-3 px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-[13.5px] font-medium text-ink">
                Выбрано: {documentsLabel(selectedIds.length)}
              </p>
              <Button size="sm" onClick={askSelected} disabled={busy}>
                Спросить по выбранным
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setSelected(new Set())}
                disabled={busy}
              >
                Снять выделение
              </Button>
            </div>

            {canEdit ? (
              <div className="flex flex-wrap items-end gap-2">
                <label className="text-[12px] text-ink-soft">
                  Тег
                  <input
                    value={tagKey}
                    onChange={(event) => setTagKey(event.target.value)}
                    placeholder="коллекция"
                    maxLength={64}
                    className="mt-1 block min-h-11 w-36 rounded-control border border-rule-strong bg-sheet px-2 text-[16px] text-ink outline-none md:text-[14px] focus:border-ink md:min-h-9"
                  />
                </label>
                <label className="text-[12px] text-ink-soft">
                  Значение
                  <input
                    value={tagValue}
                    onChange={(event) => setTagValue(event.target.value)}
                    placeholder="2026"
                    maxLength={64}
                    className="mt-1 block min-h-11 w-36 rounded-control border border-rule-strong bg-sheet px-2 text-[16px] text-ink outline-none md:text-[14px] focus:border-ink md:min-h-9"
                  />
                </label>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void assignTag()}
                  disabled={busy || !tagKey.trim()}
                >
                  Назначить тег
                </Button>
                {confirmDelete ? (
                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => void deleteSelected()}
                    disabled={busy}
                    onBlur={() => setConfirmDelete(false)}
                  >
                    {busy ? 'Удаляю…' : `Точно удалить: ${selectedIds.length}? Ещё раз`}
                  </Button>
                ) : (
                  <Button
                    variant="quietDanger"
                    size="sm"
                    onClick={() => setConfirmDelete(true)}
                    disabled={busy}
                  >
                    Удалить
                  </Button>
                )}
              </div>
            ) : null}

            {progress ? (
              <p role="status" className="numeric font-mono text-[11px] text-ink-faint">
                Обработка {progress.done} из {progress.total}
              </p>
            ) : null}
            {actionError ? (
              <p role="alert" className="text-[12px] text-rust">
                {actionError}
              </p>
            ) : null}
          </div>
        </Card>
      ) : null}

      <Card
        title={
          filtering
            ? `Найдено: ${documentsLabel(shown.length)}`
            : needle
              ? `Найдено: ${total}`
              : documentsLabel(total)
        }
        actions={
          shown.length > 0 ? (
            <label className="flex items-center gap-2 text-[12px] text-ink-soft">
              <input
                type="checkbox"
                className="size-4 accent-ink"
                checked={allShownSelected}
                onChange={toggleAll}
              />
              Выбрать все на странице
            </label>
          ) : null
        }
      >
        {index.isPending ? (
          <div className="px-4 py-8">
            <Spinner label="Загружаю документы…" />
          </div>
        ) : null}

        {index.isError ? (
          <div className="px-4 py-4">
            <ErrorNotice
              error={index.error}
              title="Список не загрузился"
              onRetry={() => void index.refetch()}
            />
          </div>
        ) : null}

        {!index.isPending && !index.isError && shown.length === 0 ? (
          filtering ? (
            <EmptyState
              title="Под фильтр ничего не подошло"
              action={
                <Button variant="secondary" size="sm" onClick={clearFilters}>
                  Сбросить фильтры
                </Button>
              }
            >
              Попробуйте другой тег или источник.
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
              action={
                <Link
                  to="/queue"
                  className="text-[13px] font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 hover:decoration-ink"
                >
                  Перейти к загрузке
                </Link>
              }
            >
              Ни одного документа: сначала загрузите файлы.
            </EmptyState>
          )
        ) : null}

        <ul className="divide-y divide-rule">
          {shown.map((document) => (
            <DocumentRow
              key={document.document_id}
              document={document}
              selected={selected.has(document.document_id)}
              onSelect={toggleSelection}
              activeTags={tags}
              onRename={async (documentId, title) => {
                await meta.mutateAsync({ documentId, title })
              }}
              onFilterTag={applyTag}
              canRename={canEdit}
            />
          ))}
        </ul>

        {documents.length < total ? (
          <footer className="flex flex-wrap items-center gap-3 border-t border-rule px-4 py-3">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void index.fetchNextPage()}
              disabled={index.isFetchingNextPage}
            >
              {index.isFetchingNextPage
                ? 'Загружаю…'
                : `Показать ещё (${total - documents.length})`}
            </Button>
            <span className="numeric font-mono text-[11px] text-ink-faint">
              Показано {documents.length} из {total}
              {filtering ? ` · под фильтр: ${shown.length}` : ''}
            </span>
          </footer>
        ) : null}
      </Card>
    </div>
  )
}

function chipClass(active: boolean): string {
  return `min-h-9 rounded-[3px] border px-2 py-1 font-mono text-[11px] transition-colors duration-150 ease-out-quick ${
    active
      ? 'border-ink bg-ink text-sheet'
      : 'border-rule bg-sheet text-ink-soft hover:border-ink-faint hover:text-ink'
  }`
}
