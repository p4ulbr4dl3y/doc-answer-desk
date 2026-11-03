import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { can, useChunkSearch, useDocumentNames, useMe } from '@/api/queries'
import type { DocumentRef } from '@/api/queries'
import type { SearchHit } from '@/api/types'
import { Button, Card, EmptyState, ErrorNotice, PageHeader } from '@/components/ui'
import { cleanSnippet } from '@/lib/answer'
import { highlight } from '@/lib/document'
import { documentsLabel, pageLabel, plural } from '@/lib/format'
import type { SearchSearch } from '@/lib/search'
import { DEFAULT_SEARCH_K, MAX_SEARCH_K, splitHits } from '@/lib/search'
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
  file,
  query,
}: {
  hit: SearchHit
  document: DocumentRef | null | undefined
  /** Set only when another result carries the same title and the file is what differs. */
  file: string | undefined
  query: string
}) {
  const [expanded, setExpanded] = useState(false)
  const name = document?.name ?? 'Документ'
  // A page number means something only when there is more than one page to choose from.
  const page = document ? document.pages > 1 || hit.page_to > hit.page_from : false
  // A stored fragment is OCR output: it carries table markup and repeated lines that are
  // not evidence. It is cleaned before it is read or marked.
  //
  // The row prints the server's window, not the chunk. A chunk runs to 3200 characters and
  // begins where the previous one ended, so its head is somebody else's argument and the
  // words that matched are usually past any clip a row can apply — a highlight that marks
  // nothing is worse than no highlight, because the row then claims a match it does not
  // show. `Показать полностью` is the way into the whole fragment.
  const window = hit.snippet || hit.text
  const text = useMemo(
    () => cleanSnippet(expanded ? hit.text : window),
    [hit.text, window, expanded],
  )
  // The window is what a row shows; the whole chunk is behind a click, and the button only
  // claims to be there when there is more of the chunk than the window holds.
  const long = hit.text.trim().length > window.trim().length || text.length > 280

  return (
    // The row is a table of one place: the words on the left at the reading measure the
    // answer uses, what can be done with it on the right. A fragment running the width of
    // the card would leave half of every row empty and the eye with a long walk back.
    <li className="grid gap-x-8 gap-y-1 px-4 py-4 lg:grid-cols-[minmax(0,var(--container-measure))_minmax(7rem,1fr)] lg:items-start">
      <div className="min-w-0">
        {/* The page stays on the title's line, and the title wraps instead of being cut:
            "Сводная статистическая информация ... на 1 июня" and "... на 1 декабря" are
            different documents that truncate to the same row. */}
        <div className="flex items-baseline gap-x-2">
          <span className="line-clamp-3 min-w-0 text-small font-medium text-ink">{name}</span>
          {page ? (
            <span className="numeric shrink-0 font-mono text-caption text-ink-faint">
              {pageLabel(hit.page_from, hit.page_to)}
            </span>
          ) : null}
        </div>
        {file ? (
          <p className="numeric truncate font-mono text-caption text-ink-faint" title={file}>
            {file}
          </p>
        ) : null}
        {/* `pre-line`, not `normal`: the cleaned fragment keeps a line per table row, and
            that line is the only thing that says where one row of numbers ends. A wrapped
            sentence is one line of text and flows as one. */}
        <p
          className={`prose-text mt-2 whitespace-pre-line break-words ${
            long && !expanded ? 'line-clamp-4' : ''
          }`}
        >
          <Snippet text={text} query={query} />
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 lg:justify-end lg:gap-x-5">
        {long ? (
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => setExpanded((open) => !open)}
            className="inline-flex min-h-11 items-center text-small text-ink-soft transition-colors duration-150 ease-out-quick can-hover:text-ink lg:min-h-8"
          >
            {expanded ? 'Свернуть' : 'Показать полностью'}
          </button>
        ) : null}
        <Link
          to="/corpus/$documentId"
          params={{ documentId: hit.document_id }}
          search={{ page_from: hit.page_from, page_to: hit.page_to }}
          className="inline-flex min-h-11 items-center text-small font-medium text-ink underline decoration-marker decoration-2 underline-offset-4 transition-colors duration-150 ease-out-quick can-hover:decoration-ink lg:min-h-8"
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
    if (!results.isPending) return
    startedAt.current = Date.now()
    const id = window.setInterval(() => {
      setProgress({ q, seconds: Math.round((Date.now() - startedAt.current) / 1000) })
    }, 500)
    return () => window.clearInterval(id)
  }, [results.isPending, q])
  const seconds = progress && progress.q === q && results.isPending ? progress.seconds : 0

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
  const { exact, related } = useMemo(() => splitHits(hits, q), [hits, q])
  const shown = useMemo(() => [...exact, ...related], [exact, related])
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
  const status = results.isError
    ? 'Поиск не выполнился'
    : results.isPending
      ? 'Ищу в документах'
      : found
        ? `Найдено ${counts}`
        : related.length > 0
          ? 'В найденных фрагментах нет слов запроса'
          : 'Ничего не найдено'

  return (
    <div className="space-y-5">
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
            placeholder="Например: сроки оплаты"
            className="field font-serif md:text-read"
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
        <Card>
          <EmptyState title="Нет доступа к поиску">
            Ваш доступ не включает поиск по документам. Попросите администратора его расширить.
          </EmptyState>
        </Card>
      ) : null}

      {/* A search that takes seconds says so in one quiet line under the field, with the
          real number of them. An empty card waiting for content is furniture: it takes a
          border, a heading row and a placeholder to say what one line already says. */}
      {allowed && q && results.isPending ? (
        <p className="numeric px-1 text-caption text-ink-faint" aria-hidden="true">
          Ищу…{seconds >= 1 ? ` ${seconds} с` : ''}
        </p>
      ) : null}

      {allowed && q && !results.isPending ? (
        <Card
          // The line above the list carries only what the query found. "Результаты" over a
          // list of results says nothing the list does not.
          subtitle={listings ? <span className="numeric">{counts}</span> : undefined}
          actions={
            listings && shown.length > 0 ? (
              <Button variant="secondary" size="sm" onClick={() => askAbout(shown)}>
                Спросить по этим документам
              </Button>
            ) : undefined
          }
        >
          {results.isError ? (
            <div className="px-4 py-4">
              <ErrorNotice
                error={results.error}
                title="Поиск не выполнился"
                onRetry={() => void results.refetch()}
              />
            </div>
          ) : null}

          {results.data && shown.length === 0 ? (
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

          {results.data && exact.length === 0 && related.length > 0 && !revealed ? (
            <EmptyState
              title="В найденных местах нет слов запроса"
              action={
                <div className="flex flex-wrap items-center justify-center gap-2">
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
          ) : null}

          {listings ? (
            <ul className="divide-y divide-rule">
              {exact.map((hit) => (
                <Hit
                  key={hit.chunk_id}
                  hit={hit}
                  document={names.get(hit.document_id)}
                  file={filesFor(hit, names, colliding)}
                  query={q}
                />
              ))}
              {related.length > 0 ? (
                <li className="px-4 py-2 text-caption leading-5 text-ink-faint">
                  Ближайшее по смыслу — слов запроса здесь нет
                </li>
              ) : null}
              {related.map((hit) => (
                <Hit
                  key={hit.chunk_id}
                  hit={hit}
                  document={names.get(hit.document_id)}
                  file={filesFor(hit, names, colliding)}
                  query={q}
                />
              ))}
            </ul>
          ) : null}

          {/* The window is `k` fragments wide and the server cuts at it, so a full list is a
              list that may have been cut. It says so and offers the next window; the count
              it cannot print is the one behind the cut, which nobody knows. */}
          {listings && shown.length >= k && k < MAX_SEARCH_K ? (
            <footer className="flex flex-wrap items-center gap-3 border-t border-rule px-4 py-3">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => update({ k: Math.min(k + DEFAULT_SEARCH_K, MAX_SEARCH_K) })}
              >
                Показать ещё {Math.min(k + DEFAULT_SEARCH_K, MAX_SEARCH_K) - k}
              </Button>
            </footer>
          ) : null}
        </Card>
      ) : null}
    </div>
  )
}

/** The file name of a row whose title is shared by another row in the same list. */
function filesFor(
  hit: SearchHit,
  names: Map<string, DocumentRef | null>,
  colliding: Set<string>,
): string | undefined {
  const ref = names.get(hit.document_id)
  return ref && colliding.has(ref.name) ? ref.file : undefined
}
