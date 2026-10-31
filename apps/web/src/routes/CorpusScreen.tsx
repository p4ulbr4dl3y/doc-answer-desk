import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useMemo, useState } from 'react'

import { documentsOf, useCorpusIndex } from '@/api/queries'
import { Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { chunksLabel, documentsLabel, pagesLabel, sourceInfo } from '@/lib/format'
import { CORPUS_PAGE_SIZE } from '@/lib/search'

type Sort = 'title' | 'pages' | 'chunks'

const SORTS: Record<Sort, string> = {
  title: 'по названию',
  pages: 'по числу страниц',
  chunks: 'по числу фрагментов',
}

export function CorpusScreen() {
  const search = useSearch({ from: '/corpus' })
  const navigate = useNavigate()
  const index = useCorpusIndex()
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState<Sort>('title')

  const documents = useMemo(() => documentsOf(index.data), [index.data])

  const categories = useMemo(() => {
    const counts = new Map<string, { label: string; count: number }>()
    for (const document of documents) {
      const info = sourceInfo(document.source, document.document_id)
      if (!info.category) continue
      const entry = counts.get(info.category) ?? { label: info.categoryLabel, count: 0 }
      entry.count += 1
      counts.set(info.category, entry)
    }
    return [...counts.entries()].sort((a, b) => a[1].label.localeCompare(b[1].label, 'ru'))
  }, [documents])

  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase('ru-RU')
    const rows = documents
      .map((document) => ({ document, info: sourceInfo(document.source, document.document_id) }))
      .filter(({ info }) => {
        if (search.cat && info.category !== search.cat) return false
        if (!needle) return true
        return (
          info.title.toLocaleLowerCase('ru-RU').includes(needle) ||
          info.file.toLocaleLowerCase('ru-RU').includes(needle)
        )
      })
    rows.sort((a, b) => {
      if (sort === 'pages') {
        const left = b.document.page_to - b.document.page_from
        const right = a.document.page_to - a.document.page_from
        return left - right
      }
      if (sort === 'chunks') return b.document.chunks - a.document.chunks
      return a.info.title.localeCompare(b.info.title, 'ru')
    })
    return rows
  }, [documents, query, search.cat, sort])

  const visible = filtered.slice(0, search.limit)
  const total = index.data?.pages[0]?.total ?? documents.length

  function setCategory(cat: string | undefined) {
    void navigate({ to: '/corpus', search: { limit: search.limit, cat } })
  }

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Корпус</h1>
          <p className="mt-1 text-sm text-neutral-600">
            Документы, по которым отвечает ассистент. Откройте любой, чтобы прочитать.
          </p>
        </div>
        <p className="text-sm text-neutral-600">
          {index.isPending ? 'загружаю…' : documentsLabel(total)}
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
            className="min-h-11 w-full rounded-lg border border-neutral-300 bg-white px-3 text-sm outline-none focus:border-neutral-900"
          />
        </label>
        <label className="text-xs text-neutral-500">
          <span className="sr-only">Сортировка</span>
          <select
            value={sort}
            onChange={(event) => setSort(event.target.value as Sort)}
            className="min-h-11 rounded-lg border border-neutral-300 bg-white px-2 text-sm text-neutral-800"
          >
            {(Object.keys(SORTS) as Sort[]).map((key) => (
              <option key={key} value={key}>
                {SORTS[key]}
              </option>
            ))}
          </select>
        </label>
      </div>

      {categories.length > 1 ? (
        <ul className="flex flex-wrap gap-2">
          <li>
            <button
              type="button"
              onClick={() => setCategory(undefined)}
              aria-pressed={!search.cat}
              className={`min-h-11 rounded-full border px-3 text-xs font-medium transition-colors ${
                search.cat
                  ? 'border-neutral-300 bg-white text-neutral-700 hover:border-neutral-500'
                  : 'border-neutral-900 bg-neutral-900 text-white'
              }`}
            >
              Все
            </button>
          </li>
          {categories.map(([key, entry]) => (
            <li key={key}>
              <button
                type="button"
                onClick={() => setCategory(key)}
                aria-pressed={search.cat === key}
                className={`min-h-11 rounded-full border px-3 text-xs font-medium transition-colors ${
                  search.cat === key
                    ? 'border-neutral-900 bg-neutral-900 text-white'
                    : 'border-neutral-300 bg-white text-neutral-700 hover:border-neutral-500'
                }`}
              >
                {entry.label} <span className="text-neutral-400">{entry.count}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}

      <Card
        title={
          query || search.cat
            ? `Найдено: ${filtered.length} из ${documents.length}`
            : 'Все документы'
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
              title="Корпус не загрузился"
              onRetry={() => void index.refetch()}
            />
          </div>
        ) : null}

        {!index.isPending && documents.length === 0 ? (
          <EmptyState
            title="Корпус пуст"
            action={
              <Link to="/queue" className="text-sm font-medium text-sky-800 hover:underline">
                Перейти к индексации
              </Link>
            }
          >
            Ни одного документа: сначала проиндексируйте источники.
          </EmptyState>
        ) : null}

        {documents.length > 0 && filtered.length === 0 ? (
          <EmptyState
            title="Ничего не нашлось"
            action={
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  setQuery('')
                  setCategory(undefined)
                }}
              >
                Сбросить фильтры
              </Button>
            }
          >
            Попробуйте другое слово или другую категорию.
          </EmptyState>
        ) : null}

        <ul className="divide-y divide-neutral-100">
          {visible.map(({ document, info }) => (
            <li key={document.document_id}>
              <Link
                to="/corpus/$documentId"
                params={{ documentId: document.document_id }}
                className="flex min-h-16 items-center gap-3 px-4 py-3 transition-colors hover:bg-neutral-50 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-neutral-900"
              >
                <span className="min-w-0 flex-1">
                  <span
                    className="block truncate text-sm font-medium text-sky-900"
                    title={info.file}
                  >
                    {info.title}
                  </span>
                  <span className="mt-0.5 block text-xs text-neutral-500">
                    {pagesLabel(document.page_from, document.page_to)} ·{' '}
                    {chunksLabel(document.chunks)}
                  </span>
                </span>
                <span aria-hidden="true" className="text-neutral-400">
                  ›
                </span>
              </Link>
            </li>
          ))}
        </ul>

        {filtered.length > visible.length ? (
          <footer className="border-t border-neutral-200 px-4 py-3">
            <Button
              variant="secondary"
              size="sm"
              onClick={() =>
                void navigate({
                  to: '/corpus',
                  search: { limit: search.limit + CORPUS_PAGE_SIZE, cat: search.cat },
                })
              }
            >
              Показать ещё ({filtered.length - visible.length})
            </Button>
          </footer>
        ) : null}
      </Card>
    </div>
  )
}
