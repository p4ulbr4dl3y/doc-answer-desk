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
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="numeric font-mono text-[11px] text-ink-faint">
          {String(rank).padStart(2, '0')}
        </span>
        <Badge tone={TONES[hit.score_kind]}>{matchKindLabel(hit.score_kind)}</Badge>
        <span className="truncate text-[12px] text-ink-soft">
          {fileName(hit.source) || 'Документ'}
        </span>
        <span aria-hidden="true" className="text-ink-faint">
          ·
        </span>
        <span className="numeric font-mono text-[11px] text-ink-faint">
          {pageLabel(hit.page_from, hit.page_to)}
        </span>
      </div>
      <p className="prose-text mt-2 max-w-[70ch] break-words">{hit.text}</p>
      <div className="mt-3">
        <Link
          to="/corpus/$documentId"
          params={{ documentId: hit.document_id }}
          search={{ page_from: hit.page_from, page_to: hit.page_to }}
          className="text-[12px] font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 hover:decoration-ink"
        >
          Открыть страницу
        </Link>
      </div>
    </li>
  )
}

const SELECT =
  'min-h-11 rounded-control border border-rule-strong bg-sheet px-1.5 text-[13px] text-ink outline-none focus:border-ink md:min-h-8'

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
    <div className="space-y-5">
      <header className="border-b border-rule pb-5">
        <h1 className="font-serif text-[26px] leading-8 tracking-[-0.01em] text-ink sm:text-[30px]">
          Поиск по документам
        </h1>
        <p className="mt-1.5 max-w-lg text-[13.5px] leading-6 text-ink-soft">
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
            className="min-h-11 w-full rounded-control border border-rule-strong bg-sheet px-3 font-serif text-[16px] text-ink outline-none placeholder:text-ink-faint focus:border-ink"
          />
        </label>
        <Button type="submit" disabled={draft.trim().length === 0}>
          Найти
        </Button>
      </form>

      <details className="border border-rule bg-sheet px-4 py-3 text-[13px]">
        <summary className="cursor-pointer select-none text-ink-soft">Настройки поиска</summary>
        <div className="mt-3 flex flex-wrap items-center gap-4 text-ink-soft">
          <label className="flex items-center gap-2">
            <span>Показать</span>
            <select
              value={k}
              onChange={(event) => update({ k: Number(event.target.value) })}
              className={SELECT}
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
              className={SELECT}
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
              className={SELECT}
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

          <ul className="divide-y divide-rule">
            {hits.map((hit, index) => (
              <Hit key={hit.chunk_id} hit={hit} rank={index + 1} />
            ))}
          </ul>
        </Card>
      ) : null}
    </div>
  )
}
