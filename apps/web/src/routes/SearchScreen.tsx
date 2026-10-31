import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useState } from 'react'
import type { FormEvent } from 'react'

import { can, useChunkSearch, useMe } from '@/api/queries'
import type { SearchHit } from '@/api/types'
import { Badge, Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { documentsLabel, fileName, pageLabel, plural } from '@/lib/format'
import type { SearchSearch } from '@/lib/search'
import { DEFAULT_SEARCH_K, matchKindLabel } from '@/lib/search'

// The label says how a passage matched, not which ranking formula produced the number:
// scores of different kinds are not comparable, and a number invites the wrong question.
const TONES = {
  cosine: 'blue',
  lexical: 'neutral',
  bm25: 'neutral',
  rrf: 'green',
  rerank: 'amber',
  other: 'neutral',
} as const

const K_OPTIONS = [5, 10, 20, 50]
const CANDIDATE_OPTIONS = [50, 100, 200]
const PER_DOCUMENT_OPTIONS = [1, 2, 3, 5]

function Hit({ hit, rank }: { hit: SearchHit; rank: number }) {
  return (
    <li className="px-4 py-4">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-neutral-500">
        <span className="font-semibold text-neutral-700">{rank}</span>
        <Badge tone={TONES[hit.score_kind]}>{matchKindLabel(hit.score_kind)}</Badge>
        <span>{fileName(hit.source) || 'Документ'}</span>
        <span aria-hidden="true">·</span>
        <span>{pageLabel(hit.page_from, hit.page_to)}</span>
      </div>
      <p className="mt-2 whitespace-pre-wrap break-words text-sm text-neutral-900">{hit.text}</p>
      <div className="mt-3">
        <Link
          to="/corpus/$documentId"
          params={{ documentId: hit.document_id }}
          search={{ page_from: hit.page_from, page_to: hit.page_to }}
          className="text-sm font-medium text-sky-800 underline-offset-2 hover:underline"
        >
          Открыть страницу
        </Link>
      </div>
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
    <div className="space-y-4">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Поиск по документам</h1>
        <p className="mt-1 text-sm text-neutral-600">
          Найдёт подходящие места в документах за секунды, без ожидания ответа.
        </p>
      </header>

      <form onSubmit={submit} className="flex flex-wrap items-center gap-2">
        <label className="min-w-0 flex-1 basis-64">
          <span className="sr-only">Что найти</span>
          <input
            type="search"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="Например: сроки оплаты"
            className="min-h-11 w-full rounded-lg border border-neutral-300 bg-white px-3 text-sm outline-none focus:border-neutral-900"
          />
        </label>
        <Button type="submit" disabled={draft.trim().length === 0}>
          Найти
        </Button>
      </form>

      <details className="rounded-lg border border-neutral-200 bg-white px-4 py-3 text-sm">
        <summary className="cursor-pointer select-none font-medium text-neutral-800">
          Настройки поиска
        </summary>
        <div className="mt-3 flex flex-wrap items-center gap-4 text-neutral-700">
          <label className="flex items-center gap-2">
            <span>Показать</span>
            <select
              value={k}
              onChange={(event) => update({ k: Number(event.target.value) })}
              className="min-h-11 rounded-lg border border-neutral-300 bg-white px-2 md:min-h-8"
            >
              {K_OPTIONS.map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2">
            <span>Просмотреть вариантов</span>
            <select
              value={params.candidates ?? ''}
              onChange={(event) =>
                update({ candidates: event.target.value ? Number(event.target.value) : undefined })
              }
              className="min-h-11 rounded-lg border border-neutral-300 bg-white px-2 md:min-h-8"
            >
              <option value="">автоматически</option>
              {CANDIDATE_OPTIONS.map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2">
            <span>Не больше с одного документа</span>
            <select
              value={params.max_per_document ?? ''}
              onChange={(event) =>
                update({
                  max_per_document: event.target.value ? Number(event.target.value) : undefined,
                })
              }
              className="min-h-11 rounded-lg border border-neutral-300 bg-white px-2 md:min-h-8"
            >
              <option value="">без ограничения</option>
              {PER_DOCUMENT_OPTIONS.map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>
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
              : `${hits.length} ${plural(hits.length, 'фрагмент', 'фрагмента', 'фрагментов')} · ${documentsLabel(documents)}`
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
            <div className="px-4 py-8">
              <Spinner label="Ищу…" />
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
              Попробуйте другие слова или расширьте поиск в настройках.
            </EmptyState>
          ) : null}

          <ul className="divide-y divide-neutral-100">
            {hits.map((hit, index) => (
              <Hit key={hit.chunk_id} hit={hit} rank={index + 1} />
            ))}
          </ul>
        </Card>
      ) : null}
    </div>
  )
}
