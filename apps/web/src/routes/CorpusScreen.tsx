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
import {
  Button,
  Card,
  EmptyState,
  ErrorNotice,
  PageHeader,
  Select,
  Skeleton,
} from '@/components/ui'
import {
  encodeTag,
  filterDocuments,
  hasTag,
  isFiltering,
  parseTag,
  tagFacets,
  tagLabel,
  toggleTag,
} from '@/lib/corpus'
import type { CorpusFilters, Origin, Tag } from '@/lib/corpus'
import { documentsLabel } from '@/lib/format'
import { usePageTitle } from '@/lib/title'

type Sort = 'title' | 'pages'

const SORTS: Record<Sort, string> = {
  title: 'По названию',
  pages: 'По числу страниц',
}

const PAGE_SIZE = 50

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
      <PageHeader
        title="Документы"
        description="Всё, по чему ассистент может ответить. Откройте документ, чтобы прочитать страницы."
      />

      <div className="flex flex-wrap items-center gap-2">
        <label className="min-w-0 flex-1 basis-64">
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
          onChange={(value) => setSort(value as Sort)}
          label="Сортировка"
          className="min-w-40"
          options={(Object.keys(SORTS) as Sort[]).map((key) => ({
            value: key,
            label: SORTS[key],
          }))}
        />
      </div>

      {tagOptions.length > 0 || filtering ? (
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Фильтры">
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
        <div className="sticky top-[env(safe-area-inset-top)] z-20 -mx-1 rounded-panel border border-rule-strong bg-sheet/95 px-3 py-2 shadow-pop backdrop-blur md:top-16">
          {/*
            A phone gets two rows - what is selected and how to clear it, then the one
            action and the rare destructive one - because four controls on one line shrink
            the primary button into an unreadable stump. On a desktop they sit in a row.
          */}
          <div className="flex flex-col gap-1.5 md:flex-row md:flex-wrap md:items-center md:gap-x-2 md:gap-y-1">
            <div className="flex items-center justify-between gap-2 md:contents">
              <p className="text-small font-medium text-ink">
                Выбрано: {documentsLabel(selectedIds.length)}
              </p>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setSelected(new Set())}
                disabled={busy}
              >
                Снять выбор
              </Button>
            </div>
            <div className="flex items-center gap-2 md:contents">
              <Button
                size="sm"
                onClick={askSelected}
                disabled={busy}
                className="flex-1 md:flex-none"
              >
                Спросить по выбранным
              </Button>
              {canEdit ? (
                <span
                  className={confirmDelete ? 'basis-full md:ml-auto md:basis-auto' : 'md:ml-auto'}
                >
                  {confirmDelete ? (
                    <Button
                      variant="danger"
                      size="sm"
                      onClick={() => void deleteSelected()}
                      disabled={busy}
                      onBlur={() => setConfirmDelete(false)}
                      className="w-full md:w-auto"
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
                </span>
              ) : null}
            </div>
          </div>

          {canEdit ? (
            <details className="mt-1 border-t border-rule pt-1">
              <summary className="flex min-h-11 cursor-pointer select-none items-center text-small text-ink-soft transition-colors hover:text-ink">
                Изменить теги
              </summary>
              <div className="flex flex-wrap items-end gap-2 pb-1">
                <label className="text-caption text-ink-soft">
                  Тег
                  <input
                    value={tagKey}
                    onChange={(event) => setTagKey(event.target.value)}
                    placeholder="коллекция"
                    maxLength={64}
                    className="field mt-1 w-36"
                  />
                </label>
                <label className="text-caption text-ink-soft">
                  Значение
                  <input
                    value={tagValue}
                    onChange={(event) => setTagValue(event.target.value)}
                    placeholder="2026"
                    maxLength={64}
                    className="field mt-1 w-36"
                  />
                </label>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void assignTag()}
                  disabled={busy || !tagKey.trim()}
                >
                  Назначить
                </Button>
              </div>
            </details>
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

      <Card
        title={
          // A count is only a fact once the list is here: while loading or after a failed
          // request "0 документов" would claim the corpus is empty when nobody knows.
          index.isPending || index.isError
            ? 'Документы'
            : filtering && shown.length > 0
              ? `Найдено: ${documentsLabel(shown.length)}`
              : needle && total > 0
                ? `Найдено: ${total}`
                : total > 0
                  ? documentsLabel(total)
                  : 'Документы'
        }
        actions={
          shown.length > 0 ? (
            <label className="flex min-h-11 items-center gap-2 text-caption text-ink-soft">
              <input
                type="checkbox"
                className="size-5 accent-ink"
                checked={allShownSelected}
                onChange={toggleAll}
              />
              Выбрать все
            </label>
          ) : null
        }
      >
        {index.isPending ? (
          <div className="px-4 py-4">
            <Skeleton rows={5} />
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
              action={
                <Link
                  to="/queue"
                  className="text-small font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 hover:decoration-ink"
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
            <span className="numeric font-mono text-caption text-ink-faint">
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
  return `min-h-11 rounded-control border px-2.5 py-1 font-mono text-caption transition-colors duration-150 ease-out-quick md:min-h-9 ${
    active
      ? 'border-ink bg-ink text-sheet'
      : 'border-rule bg-sheet text-ink-soft hover:border-ink-faint hover:text-ink'
  }`
}
