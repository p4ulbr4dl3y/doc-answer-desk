import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import type { FormEvent } from 'react'

import { can, useChunkSearch, useDocumentNames, useMe } from '@/api/queries'
import type { DocumentRef } from '@/api/queries'
import type { SearchHit } from '@/api/types'
import { Button, Card, EmptyState, ErrorNotice, PageHeader, Skeleton } from '@/components/ui'
import { highlight } from '@/lib/document'
import { documentsLabel, pageLabel, plural } from '@/lib/format'
import type { SearchSearch } from '@/lib/search'
import { DEFAULT_SEARCH_K } from '@/lib/search'
import { usePageTitle } from '@/lib/title'

/** The matched words, marked the way the product marks text: a highlighter sweep. */
function Snippet({ text, query }: { text: string; query: string }) {
  return (
    <>
      {highlight(text, query).map((segment, index) =>
        segment.hit ? (
          <mark key={index} className="highlight text-ink">
            {segment.text}
          </mark>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </>
  )
}

/** One found place: which document, which page, and the words around the match. */
function Hit({
  hit,
  document,
  query,
}: {
  hit: SearchHit
  document: DocumentRef | null | undefined
  query: string
}) {
  const [expanded, setExpanded] = useState(false)
  const name = document?.name ?? 'Документ'
  // A page number means something only when there is more than one page to choose from.
  const page = document ? document.pages > 1 || hit.page_to > hit.page_from : false
  const long = hit.text.length > 280

  return (
    <li className="px-4 py-4">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className="min-w-0 truncate text-small font-medium text-ink">{name}</span>
        {page ? (
          <span className="numeric font-mono text-caption text-ink-faint">
            {pageLabel(hit.page_from, hit.page_to)}
          </span>
        ) : null}
      </div>
      <p
        className={`prose-text mt-2 max-w-[68ch] whitespace-normal break-words ${
          long && !expanded ? 'line-clamp-4' : ''
        }`}
      >
        <Snippet text={hit.text} query={query} />
      </p>
      <div className="mt-1 flex flex-wrap items-center gap-x-4">
        {long ? (
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => setExpanded((open) => !open)}
            className="inline-flex min-h-11 items-center text-small font-medium text-ink-soft underline decoration-rule underline-offset-4 transition-colors hover:text-ink hover:decoration-ink"
          >
            {expanded ? 'Свернуть' : 'Показать полностью'}
          </button>
        ) : null}
        <Link
          to="/corpus/$documentId"
          params={{ documentId: hit.document_id }}
          search={{ page_from: hit.page_from, page_to: hit.page_to }}
          className="inline-flex min-h-11 items-center text-small font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 hover:decoration-ink"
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

  /** Nothing matched word for word; the assistant may still find it by meaning. */
  function askInChat() {
    void navigate({ to: '/', search: { q, k } })
  }

  const hits = useMemo(() => results.data?.hits ?? [], [results.data])
  // `Hit.source` is the pipeline that produced the hit, not a document name; the name
  // comes from the corpus by id, the same lookup citations already use.
  const names = useDocumentNames(useMemo(() => hits.map((hit) => hit.document_id), [hits]))
  const documents = new Set(hits.map((hit) => hit.document_id)).size

  return (
    <div className="space-y-5">
      <PageHeader
        title="Поиск по документам"
        description="Найдите нужное место в документах, не дожидаясь ответа ассистента."
      />

      <div className="relative">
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
      </div>

      {!allowed && me.data ? (
        <Card>
          <EmptyState title="Нет доступа к поиску">
            Ваш доступ не включает поиск по документам. Попросите администратора его расширить.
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
              : results.isError
                ? 'Поиск'
                : hits.length > 0
                  ? `${hits.length} ${plural(hits.length, 'место', 'места', 'мест')} · ${documentsLabel(documents)}`
                  : 'Результаты'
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
            <EmptyState
              title="Ничего не нашлось"
              action={
                <Button variant="secondary" size="sm" onClick={askInChat}>
                  Спросить в чате
                </Button>
              }
            >
              Попробуйте другие слова или задайте вопрос целиком — ассистент ответит по документам.
            </EmptyState>
          ) : null}

          <ul className="divide-y divide-rule">
            {hits.map((hit) => (
              <Hit key={hit.chunk_id} hit={hit} document={names.get(hit.document_id)} query={q} />
            ))}
          </ul>
        </Card>
      ) : null}
    </div>
  )
}
