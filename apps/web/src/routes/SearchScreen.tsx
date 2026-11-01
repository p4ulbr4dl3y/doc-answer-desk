import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useState } from 'react'
import type { FormEvent } from 'react'

import { can, useChunkSearch, useMe } from '@/api/queries'
import type { SearchHit } from '@/api/types'
import {
  Button,
  Card,
  EmptyState,
  ErrorNotice,
  PageHeader,
  Select,
  Skeleton,
} from '@/components/ui'
import { documentsLabel, fileName, pageLabel, plural } from '@/lib/format'
import type { SearchSearch } from '@/lib/search'
import { DEFAULT_SEARCH_K } from '@/lib/search'
import { usePageTitle } from '@/lib/title'

const K_OPTIONS = [5, 10, 20, 50]
const PER_DOCUMENT_OPTIONS = [1, 2, 3, 5]

/** One found place: which document, which page, and the words around the match. */
function Hit({ hit }: { hit: SearchHit }) {
  return (
    <li className="px-4 py-4">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className="min-w-0 truncate text-small font-medium text-ink">
          {fileName(hit.source) || 'Документ'}
        </span>
        <span className="numeric font-mono text-caption text-ink-faint">
          {pageLabel(hit.page_from, hit.page_to)}
        </span>
      </div>
      <p className="prose-text mt-2 max-w-[68ch] break-words">{hit.text}</p>
      <Link
        to="/corpus/$documentId"
        params={{ documentId: hit.document_id }}
        search={{ page_from: hit.page_from, page_to: hit.page_to }}
        className="mt-2 inline-flex text-small font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 hover:decoration-ink"
      >
        Открыть страницу
      </Link>
    </li>
  )
}

export function SearchScreen() {
  const params = useSearch({ from: '/search' })
  const navigate = useNavigate({ from: '/search' })
  const me = useMe()
  const [draft, setDraft] = useState(params.q ?? '')

  const q = params.q ?? ''
  const k = params.k ?? DEFAULT_SEARCH_K
  const allowed = can(me.data, 'search')
  const results = useChunkSearch({ ...params, q, k }, allowed)
  usePageTitle(q ? `Поиск: ${q}` : 'Поиск')

  function update(patch: SearchSearch) {
    void navigate({ to: '/search', search: (prev) => ({ ...prev, ...patch }), replace: true })
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    const text = draft.trim()
    if (!text) return
    setDraft(text)
    update({ q: text })
  }

  function askAbout(hits: readonly SearchHit[]) {
    const docs = [...new Set(hits.map((hit) => hit.document_id))]
    if (docs.length === 0) return
    void navigate({ to: '/', search: { q, docs, k } })
  }

  const hits = results.data?.hits ?? []
  const documents = new Set(hits.map((hit) => hit.document_id)).size

  return (
    <div className="space-y-5">
      <PageHeader
        title="Поиск по документам"
        description="Найдите нужное место в документах, не дожидаясь ответа ассистента."
      />

      <form onSubmit={submit} className="flex flex-wrap items-center gap-2">
        <label className="min-w-0 flex-1 basis-64">
          <span className="sr-only">Что найти</span>
          <input
            type="search"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="Например: сроки оплаты"
            className="field font-serif md:text-read"
          />
        </label>
        <Button type="submit" disabled={draft.trim().length === 0}>
          Найти
        </Button>
      </form>

      <details className="group rounded-panel border border-rule bg-sheet">
        <summary className="flex min-h-11 cursor-pointer select-none items-center justify-between gap-2 px-4 text-small text-ink-soft transition-colors hover:text-ink">
          Как искать
          <svg
            viewBox="0 0 12 8"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            className="size-3 text-ink-faint transition-transform duration-150 ease-out-quick group-open:rotate-180"
          >
            <path d="M1 1.5 6 6.5l5-5" />
          </svg>
        </summary>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3 border-t border-rule px-4 py-3 text-small text-ink-soft">
          <div className="flex w-full flex-col items-start gap-1 sm:w-auto sm:flex-row sm:items-center sm:gap-2">
            <span>Сколько мест показать</span>
            <Select
              value={String(k)}
              onChange={(value) => update({ k: Number(value) })}
              label="Сколько мест показать"
              className="w-full sm:w-24"
              options={K_OPTIONS.map((value) => ({ value: String(value), label: String(value) }))}
            />
          </div>
          <div className="flex w-full flex-col items-start gap-1 sm:w-auto sm:flex-row sm:items-center sm:gap-2">
            <span>Не больше с одного документа</span>
            <Select
              value={params.max_per_document?.toString() ?? ''}
              onChange={(value) => update({ max_per_document: value ? Number(value) : undefined })}
              label="Не больше с одного документа"
              className="w-full sm:w-40"
              options={[
                { value: '', label: 'без ограничения' },
                ...PER_DOCUMENT_OPTIONS.map((value) => ({
                  value: String(value),
                  label: String(value),
                })),
              ]}
            />
          </div>
        </div>
      </details>

      {!allowed && me.data ? (
        <Card>
          <EmptyState title="Нет доступа к поиску">
            Ключ доступа не разрешает чтение документов. Обратитесь к тому, кто выдал ключ.
          </EmptyState>
        </Card>
      ) : null}

      {allowed && !q ? (
        <Card>
          <EmptyState title="Введите запрос">
            Поиск покажет места в документах, по которым ассистент собрал бы ответ.
          </EmptyState>
        </Card>
      ) : null}

      {allowed && q ? (
        <Card
          title={
            results.isPending
              ? 'Ищу…'
              : `${hits.length} ${plural(hits.length, 'место', 'места', 'мест')} · ${documentsLabel(documents)}`
          }
          actions={
            hits.length > 0 ? (
              <Button variant="secondary" size="sm" onClick={() => askAbout(hits)}>
                Спросить по этим документам
              </Button>
            ) : null
          }
        >
          {results.isPending ? (
            <div className="px-4 py-4">
              <Skeleton rows={4} />
            </div>
          ) : null}

          {results.isError ? (
            <div className="px-4 py-4">
              <ErrorNotice
                error={results.error}
                title="Поиск не выполнился"
                onRetry={() => void results.refetch()}
              />
            </div>
          ) : null}

          {results.data && hits.length === 0 ? (
            <EmptyState title="Ничего не нашлось">
              Попробуйте другие слова или расширьте поиск в параметрах.
            </EmptyState>
          ) : null}

          <ul className="divide-y divide-rule">
            {hits.map((hit) => (
              <Hit key={hit.chunk_id} hit={hit} />
            ))}
          </ul>
        </Card>
      ) : null}
    </div>
  )
}
