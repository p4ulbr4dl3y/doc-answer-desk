import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { can, useChunkSearch, useDocumentRefs, useMe } from '@/api/queries'
import type { DocumentRef } from '@/api/queries'
import { Button, Card, EmptyState, ErrorNotice, PageHeader } from '@/components/ui'
import type { SearchHit } from '@/api/types'
import { documentsLabel, plural } from '@/lib/format'
import type { SearchSearch } from '@/lib/search'
import { DEFAULT_SEARCH_K, MAX_SEARCH_K } from '@/lib/search'
import { usePageTitle } from '@/hooks/usePageTitle'
import { KEEP_PLACE } from '@/lib/nav'
import { SearchHitRow } from '@/features/search/components/SearchHitRow'

export function SearchScreen() {
  const params = useSearch({ from: '/search' })
  const navigate = useNavigate({ from: '/search' })
  const me = useMe()
  const [draft, setDraft] = useState(params.q ?? '')
  const field = useRef<HTMLInputElement>(null)
  const startedAt = useRef(0)
  const [progress, setProgress] = useState<{ q: string; seconds: number } | null>(null)
  // Which query the reader asked to see the near-misses for. Keyed by the query itself, so
  // a new search starts closed again without an effect that resets state.
  const [reveal, setReveal] = useState<string | null>(null)

  const q = params.q ?? ''
  const k = params.k ?? DEFAULT_SEARCH_K
  const allowed = can(me.data, 'search')
  const results = useChunkSearch({ ...params, q, k }, allowed)
  usePageTitle(q ? `Поиск: ${q}` : 'Поиск')

  // This screen exists for one typed line, so the cursor waits there. Only on arrival:
  // a reader who tabbed away keeps their place.
  useEffect(() => {
    field.current?.focus()
  }, [])

  // A search that takes seconds must show that it is taking them. The number is the real
  // one, not an animation, and it disappears with the results. It is keyed by the query it
  // counts for, so a fast follow-up search cannot inherit the previous one's seconds.
  useEffect(() => {
    if (!results.isPending || q.length === 0) return
    startedAt.current = Date.now()
    const id = window.setInterval(() => {
      setProgress({ q, seconds: Math.round((Date.now() - startedAt.current) / 1000) })
    }, 500)
    return () => window.clearInterval(id)
  }, [results.isPending, q])
  const seconds = progress && progress.q === q && results.isPending ? progress.seconds : 0

  function update(patch: SearchSearch, keepPlace = false) {
    void navigate({
      to: '/search',
      search: (prev) => ({ ...prev, ...patch }),
      replace: true,
      // «Показать ещё» grows the list under the reader; the router's default scroll reset
      // threw them back above the field they had already scrolled past.
      ...(keepPlace ? KEEP_PLACE : {}),
    })
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    const text = draft.trim()
    if (!text) return
    setDraft(text)
    update({ q: text })
  }

  /** Nothing matched word for word; the assistant may still find it by meaning. */
  function askInChat() {
    void navigate({ to: '/', search: { q, k } })
  }

  const hits = useMemo(() => results.data?.hits ?? [], [results.data])
  // `Hit.source` is the pipeline that produced the hit, not a document name; the name
  // comes from the corpus by id, the same lookup citations already use.
  // One read for the list, not one per row. Ten hits in ten documents used to be ten
  // `GET /pages?from=0&to=0` calls for two values each - the name and the page count - which
  // is exactly the read the sources list stopped doing when citations started naming
  // themselves (ADR-0096). The ids are the whole request.
  const names = useDocumentRefs(hits)
  const exact = useMemo(() => hits.filter((hit) => hit.matched !== false), [hits])
  const related = useMemo(() => hits.filter((hit) => hit.matched === false), [hits])
  const shown = useMemo(() => [...exact, ...related], [exact, related])
  // What the pool held before the window was cut. A list exactly `k` rows long used to be
  // an educated guess ("may have been cut"); the server counts the same distinct places it
  // cut from, so "Показать ещё" can say how much more it brings - and is absent when there
  // is nothing behind it (ADR-0097).
  const total = Math.max(results.data?.total ?? shown.length, shown.length)
  const more = total - shown.length
  const documents = new Set(shown.map((hit) => hit.document_id)).size
  // Three offers in the corpus can be titled "ПУБЛИЧНАЯ ОФЕРТА" three times over; when
  // titles collide the file name is the only thing that tells them apart, so it is shown
  // for those rows only - everywhere else it is a hash the reader did not ask for.
  const colliding = useMemo(() => {
    // Two pages of one document are told apart by their page numbers, so they are not a
    // collision: only two different documents sharing a title need the file to differ.
    const documents = new Map<string, Set<string>>()
    for (const hit of shown) {
      const name = names.get(hit.document_id)?.name ?? ''
      const ids = documents.get(name) ?? new Set<string>()
      ids.add(hit.document_id)
      documents.set(name, ids)
    }
    return new Set([...documents].filter(([, ids]) => ids.size > 1).map(([name]) => name))
  }, [shown, names])

  const counts = `${shown.length} ${plural(shown.length, 'место', 'места', 'мест')} · ${documentsLabel(documents)}`
  // Retrieval answers with the nearest fragments whether or not they are near. When no
  // word of the query appears anywhere, the screen says so and keeps the near-misses
  // behind one click: ten confident rows for a typo is the opposite of honest.
  const revealed = reveal === q
  const found = exact.length > 0
  const listings = found || revealed
  // A screen with nothing asked on it has nothing to announce. An idle query reports
  // itself as pending — React Query's word for "no data yet" — so asking `isPending` first
  // told every reader who had typed nothing that a search was under way.
  const status = !q
    ? ''
    : results.isError
      ? 'Поиск не выполнился'
      : results.isPending
        ? 'Ищу в документах'
        : found
          ? `Найдено ${counts}`
          : related.length > 0
            ? 'В найденных местах нет слов запроса'
            : 'Ничего не найдено'

  return (
    // One centred column, exactly the reading measure plus its padding. The rows hold their
    // words at the measure, so a card as wide as the page leaves half of every row empty and
    // the eye reads the emptiness as a missing column; a card narrower than the measure cuts
    // the lines. 36rem + 2rem is the one width where the text, the field and the count share
    // both edges, on a phone as on a desktop.
    <div className="mx-auto w-full max-w-[calc(var(--container-measure)+2rem)] space-y-5">
      {/* No description. The screen is one field and its results: a line under the title
          saying what search is, or how big the corpus is, is read once and then in the way
          on every visit. The counts of this query belong to its results, not to the page. */}
      <PageHeader title="Поиск по документам" />

      <form onSubmit={submit} className="flex flex-wrap items-center gap-2">
        <label className="min-w-0 flex-1 basis-64">
          <span className="sr-only">Что найти</span>
          <input
            ref={field}
            type="search"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') setDraft('')
            }}
            placeholder="Например: сроки оплаты"
            className="field"
          />
        </label>
        <Button type="submit" disabled={draft.trim().length === 0}>
          Найти
        </Button>
      </form>

      {/* The result count is the answer to the action; a reader who cannot see the list
          hears it once, and the numbers are the same ones on screen. */}
      <p role="status" className="sr-only">
        {status}
      </p>

      {!allowed && me.data ? (
        <EmptyState title="Нет доступа к поиску" align="start">
          Ваш доступ не включает поиск по документам. Попросите администратора его расширить.
        </EmptyState>
      ) : null}

      {/* A search that takes seconds says so in one quiet line under the field, with the
          real number of them. An empty card waiting for content is furniture: it takes a
          border, a heading row and a placeholder to say what one line already says. */}
      {allowed && q && results.isPending ? (
        <p className="numeric font-mono px-1 text-caption text-ink-faint" aria-hidden="true">
          Ищу…{seconds >= 1 ? ` ${seconds} с` : ''}
        </p>
      ) : null}

      {/* Only the list is a card. A card is a surface for something to be in: when the
          answer is "nothing here", a border, a header and padding around one sentence is
          furniture - the sentence is already the whole of what there is to say, and the
          screen has nothing else on it. An error brings its own surface with it. */}
      {allowed && q && !results.isPending && results.isError ? (
        <ErrorNotice
          error={results.error}
          title="Поиск не выполнился"
          onRetry={() => void results.refetch()}
        />
      ) : null}

      {allowed && q && !results.isPending && !results.isError && listings ? (
        <Card
          label="Результаты поиска"
          // The line above the list carries only what the query found. "Результаты" over a
          // list of results says nothing the list does not.
          subtitle={<span className="numeric font-mono">{counts}</span>}
          // The action is on the result set, so it stands with the set's caption, where the
          // reader is before the first row, not after the last one. A link, not a box: it
          // leaves the screen with one filled control, the one that runs the search, and it
          // fits on the caption's line at every width.
          actions={
            shown.length > 0 ? (
              // An address, not a handler: the documents this query found are in the link,
              // so the chat it opens can be opened in another tab or kept as a bookmark.
              <Link
                to="/"
                search={{ q, docs: citationsOf(shown), k }}
                title="Открыть диалог по найденным документам"
                className="inline-flex min-h-11 items-center text-caption leading-5 text-ink-soft underline decoration-rule-strong underline-offset-4 can-hover:text-ink can-hover:decoration-marker can-hover:decoration-2 focus-visible:underline focus-visible:decoration-marker focus-visible:decoration-2 md:min-h-0"
              >
                Спросить по этим документам
              </Link>
            ) : null
          }
        >
          <ul className="divide-y divide-rule">
            {exact.map((hit) => (
              <SearchHitRow
                key={hit.chunk_id}
                hit={hit}
                document={names.get(hit.document_id)}
                file={filesFor(hit, names, colliding)}
                query={q}
              />
            ))}
            {/* A boundary, printed only where there is something on both sides of it. When
                the whole list is near-misses the reader has just asked for them, and the
                line would be the second caption under the first one. */}
            {exact.length > 0 && related.length > 0 ? (
              <li role="separator" className="rule-label px-4 py-2">
                Ближайшее по смыслу — слов запроса здесь нет
              </li>
            ) : null}
            {related.map((hit) => (
              <SearchHitRow
                key={hit.chunk_id}
                hit={hit}
                document={names.get(hit.document_id)}
                file={filesFor(hit, names, colliding)}
                query={q}
              />
            ))}
          </ul>

          {/* The foot of the card continues the list. The server counts the distinct places
              it cut from, so the offer carries the number and appears only when there is
              something behind it: a list that stops at `k` no longer leaves the reader to
              guess whether «Показать ещё» would bring anything. */}
          {more > 0 && k < MAX_SEARCH_K ? (
            <footer className="flex items-center justify-between gap-2 border-t border-rule px-4 py-2">
              {/* The count is the honest part of the offer: a reader deciding whether to
                  scroll further is deciding whether there is anything further. It is the
                  pool the server counted, not the window it printed. */}
              <span className="numeric font-mono text-caption text-ink-faint">
                ещё {more} {plural(more, 'место', 'места', 'мест')}
              </span>
              <Button
                variant="ghost"
                size="sm"
                disabled={results.isFetching}
                // The label ends on the card's padding line, where every other right edge
                // in the card ends; the target keeps its size and grows into the padding.
                className="-mr-3 md:-mr-2.5"
                onClick={() => update({ k: Math.min(k + DEFAULT_SEARCH_K, MAX_SEARCH_K) }, true)}
              >
                {results.isFetching ? 'Загружаю…' : 'Показать ещё'}
              </Button>
            </footer>
          ) : more > 0 ? (
            <footer className="border-t border-rule px-4 py-2">
              {/* The ceiling is the API's, not a choice of the screen: a reader who wants
                  the rest needs a narrower question, and the caption says which. */}
              <p className="numeric font-mono text-caption text-ink-faint">
                Показаны первые {MAX_SEARCH_K} мест из {total} — уточните запрос
              </p>
            </footer>
          ) : null}
        </Card>
      ) : null}

      {allowed && q && !results.isPending && !results.isError && !listings ? (
        results.data && shown.length === 0 ? (
          <EmptyState
            title="Ничего не нашлось"
            align="start"
            action={
              <Button variant="secondary" size="sm" onClick={askInChat}>
                Спросить в чате
              </Button>
            }
          >
            Попробуйте другие слова или задайте вопрос целиком — ассистент ответит по документам.
          </EmptyState>
        ) : (
          <EmptyState
            title="В найденных местах нет слов запроса"
            // The verdict answers the field above it and stands on its axis; the two ways
            // out stand under its first word, not in the middle of the column.
            align="start"
            action={
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="secondary" size="sm" onClick={() => setReveal(q)}>
                  Показать ближайшее по смыслу ({related.length})
                </Button>
                <Button variant="secondary" size="sm" onClick={askInChat}>
                  Спросить в чате
                </Button>
              </div>
            }
          >
            Проверьте написание — или посмотрите, что поиск считает близким.
          </EmptyState>
        )
      ) : null}
    </div>
  )
}

/** The documents behind a list of hits, in the order they were found, each once. */
function citationsOf(hits: readonly SearchHit[]): string[] {
  return [...new Set(hits.map((hit) => hit.document_id))]
}

/** The file name of a row whose title is shared by another row in the same list. */
function filesFor(
  hit: SearchHit,
  names: Map<string, DocumentRef | null>,
  colliding: Set<string>,
): string | undefined {
  const ref = names.get(hit.document_id)
  if (!ref || !colliding.has(ref.name)) return undefined
  return ref.file || hit.file_label || undefined
}
