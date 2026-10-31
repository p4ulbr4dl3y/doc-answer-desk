import { Link } from '@tanstack/react-router'
import { useDeferredValue, useMemo, useState } from 'react'

import { documentsOf, useCorpusIndex } from '@/api/queries'
import { Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { chunksLabel, documentName, documentsLabel, fileName, pagesLabel } from '@/lib/format'

type Sort = 'title' | 'pages' | 'chunks'

const SORTS: Record<Sort, string> = {
  title: 'по названию',
  pages: 'по числу страниц',
  chunks: 'по числу фрагментов',
}

const PAGE_SIZE = 50

export function CorpusScreen() {
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState<Sort>('title')
  // The server does the search; a deferred value keeps typing responsive without
  // inventing a debounce timer or searching only the pages already on screen.
  const needle = useDeferredValue(query.trim())
  const index = useCorpusIndex(needle, sort, PAGE_SIZE)

  const documents = useMemo(() => documentsOf(index.data), [index.data])
  const total = index.data?.pages[0]?.total ?? 0

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Корпус</h1>
        <p className="mt-1 text-sm text-neutral-600">Документы, по которым отвечает ассистент.</p>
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

      <Card title={needle ? `Найдено: ${total}` : documentsLabel(total)}>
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

        {!index.isPending && !index.isError && documents.length === 0 ? (
          needle ? (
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
              title="Корпус пуст"
              action={
                <Link to="/queue" className="text-sm font-medium text-sky-800 hover:underline">
                  Перейти к индексации
                </Link>
              }
            >
              Ни одного документа: сначала проиндексируйте источники.
            </EmptyState>
          )
        ) : null}

        <ul className="divide-y divide-neutral-100">
          {documents.map((document) => {
            const name = documentName(document)
            const file = fileName(document.source_name || document.source)
            const meta = [
              file && file !== name ? file : '',
              pagesLabel(document.page_from, document.page_to),
              chunksLabel(document.chunks),
            ]
              .filter(Boolean)
              .join(' · ')
            return (
              <li key={document.document_id}>
                <Link
                  to="/corpus/$documentId"
                  params={{ documentId: document.document_id }}
                  className="flex min-h-16 items-center gap-3 px-4 py-3 transition-colors hover:bg-neutral-50 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-neutral-900"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium text-sky-900" title={name}>
                      {name}
                    </span>
                    <span className="mt-0.5 block break-words text-xs text-neutral-500">
                      {meta}
                    </span>
                  </span>
                  <span aria-hidden="true" className="text-neutral-400">
                    ›
                  </span>
                </Link>
              </li>
            )
          })}
        </ul>

        {documents.length < total ? (
          <footer className="flex flex-wrap items-center gap-3 border-t border-neutral-200 px-4 py-3">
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
            <span className="text-xs text-neutral-500">
              Показано {documents.length} из {total}
            </span>
          </footer>
        ) : null}
      </Card>
    </div>
  )
}
