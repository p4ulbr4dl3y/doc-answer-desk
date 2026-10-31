import { useNavigate, useParams, useSearch } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'
import type { FormEvent } from 'react'

import { useChunks } from '@/api/queries'
import { Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { documentName, pageLabel, shortId } from '@/lib/format'
import type { DocumentSearch } from '@/lib/search'
import { intValue } from '@/lib/search'

function humanPage(value: FormDataEntryValue | null): number | undefined {
  const page = intValue(value, { min: 1 })
  return page === undefined ? undefined : page - 1
}

function WindowForm({
  from,
  to,
  onSubmit,
}: {
  from?: number
  to?: number
  onSubmit: (window: { page_from?: number; page_to?: number }) => void
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const startPage = humanPage(data.get('from'))
    const endPage = humanPage(data.get('to'))
    if (startPage === undefined && endPage === undefined) {
      onSubmit({})
      return
    }
    const start = startPage ?? endPage ?? 0
    const end = endPage ?? startPage ?? 0
    onSubmit({ page_from: Math.min(start, end), page_to: Math.max(start, end) })
  }

  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
      <label className="text-xs text-neutral-600">
        с страницы
        <input
          name="from"
          type="number"
          min={1}
          defaultValue={from === undefined ? '' : from + 1}
          className="mt-1 block w-24 rounded-md border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
      <label className="text-xs text-neutral-600">
        по страницу
        <input
          name="to"
          type="number"
          min={1}
          defaultValue={to === undefined ? '' : to + 1}
          className="mt-1 block w-24 rounded-md border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
      <Button type="submit" size="sm">
        Показать окно
      </Button>
    </form>
  )
}

export function DocumentScreen() {
  const { documentId } = useParams({ from: '/corpus/$documentId' })
  const search = useSearch({ from: '/corpus/$documentId' })
  const navigate = useNavigate()
  const chunks = useChunks(documentId, search.page_from, search.page_to)
  const activeRef = useRef<HTMLLIElement | null>(null)

  const windowed = search.page_from !== undefined && search.page_to !== undefined
  const span = windowed ? (search.page_to ?? 0) - (search.page_from ?? 0) : 0
  const title = documentName(chunks.data?.source ?? '', documentId)

  function open(next: DocumentSearch) {
    void navigate({ to: '/corpus/$documentId', params: { documentId }, search: next })
  }

  function shift(delta: number) {
    if (!windowed) return
    const start = Math.max(0, (search.page_from ?? 0) + delta)
    open({ page_from: start, page_to: start + span, chunk: search.chunk })
  }

  // A citation link points at one chunk in a window that may hold dozens of pages (one
  // chunk can span the whole document). Centring it on arrival is the difference between
  // "the citation opened" and "the citation is somewhere above the fold".
  useEffect(() => {
    if (!search.chunk) return
    // The router scrolls a new location to the top after the commit, so scrolling here
    // synchronously would be undone by it. One frame later the page is settled.
    const frame = requestAnimationFrame(() => {
      // `start`, not `center`: a chunk can span the whole document, and a citation is
      // read from its first line, not from somewhere in the middle.
      activeRef.current?.scrollIntoView({ block: 'start' })
    })
    return () => cancelAnimationFrame(frame)
  }, [search.chunk, chunks.data])

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="truncate text-xl font-semibold tracking-tight" title={title}>
            {title}
          </h1>
          <p className="mt-1 text-xs text-neutral-500">
            <span className="font-mono">{shortId(documentId, 16)}</span>
            {windowed
              ? ` · ${pageLabel(search.page_from ?? 0, search.page_to ?? 0)}`
              : ' · весь документ'}
          </p>
        </div>
        <WindowForm
          key={`${search.page_from ?? 'all'}-${search.page_to ?? 'all'}`}
          from={search.page_from}
          to={search.page_to}
          onSubmit={open}
        />
      </header>

      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="secondary"
          size="sm"
          onClick={() => shift(-(span + 1))}
          disabled={!windowed || (search.page_from ?? 0) === 0}
        >
          Предыдущее окно
        </Button>
        <Button variant="secondary" size="sm" onClick={() => shift(span + 1)} disabled={!windowed}>
          Следующее окно
        </Button>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => open({ chunk: search.chunk })}
          disabled={!windowed}
        >
          Весь документ
        </Button>
      </div>

      {chunks.isPending ? <Spinner label="Загружаю текст…" /> : null}

      {chunks.isError ? (
        <div className="space-y-2">
          <ErrorNotice
            error={chunks.error}
            title="Окно не загрузилось"
            onRetry={() => void chunks.refetch()}
          />
          <p className="text-sm text-neutral-600">
            Слишком широкое окно API не отдаёт: сузьте <span className="font-mono">page_from</span>{' '}
            и <span className="font-mono">page_to</span>.
          </p>
        </div>
      ) : null}

      {chunks.data ? (
        chunks.data.chunks.length === 0 ? (
          <Card>
            <EmptyState
              title={windowed ? 'В этом окне нет фрагментов' : 'Документ пуст или не найден'}
              action={
                windowed ? (
                  <Button variant="secondary" size="sm" onClick={() => open({})}>
                    Показать весь документ
                  </Button>
                ) : undefined
              }
            >
              {windowed
                ? 'Возможно, страницы за пределами документа, или он был переиндексирован.'
                : 'Ссылка могла устареть: такого документа в индексе нет.'}
            </EmptyState>
          </Card>
        ) : (
          <ol className="space-y-3">
            {chunks.data.chunks.map((chunk) => {
              const active = chunk.chunk_id === search.chunk
              return (
                <li
                  key={chunk.chunk_id}
                  id={chunk.chunk_id}
                  ref={active ? activeRef : undefined}
                  className={`scroll-mt-4 rounded-xl border bg-white px-4 py-3 shadow-sm ${
                    active ? 'border-amber-400 ring-1 ring-amber-300' : 'border-neutral-200'
                  }`}
                >
                  <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-xs text-neutral-500">
                    <span>{pageLabel(chunk.page_from, chunk.page_to)}</span>
                    <span className="font-mono">{shortId(chunk.chunk_id, 12)}</span>
                  </div>
                  <p className="prose-text">{chunk.text}</p>
                </li>
              )
            })}
          </ol>
        )
      ) : null}
    </div>
  )
}
