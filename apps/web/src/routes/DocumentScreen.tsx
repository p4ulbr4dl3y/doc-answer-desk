import { useNavigate, useParams, useSearch } from '@tanstack/react-router'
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
  pageFrom,
  pageTo,
  onSubmit,
}: {
  pageFrom?: number
  pageTo?: number
  onSubmit: (window: { pageFrom?: number; pageTo?: number }) => void
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const from = humanPage(data.get('from'))
    const to = humanPage(data.get('to'))
    if (from === undefined && to === undefined) {
      onSubmit({})
      return
    }
    const start = from ?? to ?? 0
    const end = to ?? from ?? 0
    onSubmit({ pageFrom: Math.min(start, end), pageTo: Math.max(start, end) })
  }

  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
      <label className="text-xs text-neutral-600">
        с страницы
        <input
          name="from"
          type="number"
          min={1}
          defaultValue={pageFrom === undefined ? '' : pageFrom + 1}
          className="mt-1 block w-24 rounded-md border border-neutral-300 px-2 py-1 text-sm"
        />
      </label>
      <label className="text-xs text-neutral-600">
        по страницу
        <input
          name="to"
          type="number"
          min={1}
          defaultValue={pageTo === undefined ? '' : pageTo + 1}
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
  const chunks = useChunks(documentId, search.pageFrom, search.pageTo)

  const windowed = search.pageFrom !== undefined && search.pageTo !== undefined
  const span = windowed ? (search.pageTo ?? 0) - (search.pageFrom ?? 0) : 0
  const title = documentName(chunks.data?.source ?? '', documentId)

  function open(next: DocumentSearch) {
    void navigate({ to: '/corpus/$documentId', params: { documentId }, search: next })
  }

  function shift(delta: number) {
    if (!windowed) return
    const start = Math.max(0, (search.pageFrom ?? 0) + delta)
    open({ pageFrom: start, pageTo: start + span, chunk: search.chunk })
  }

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
              ? ` · ${pageLabel(search.pageFrom ?? 0, search.pageTo ?? 0)}`
              : ' · весь документ'}
          </p>
        </div>
        <WindowForm
          key={`${search.pageFrom ?? 'all'}-${search.pageTo ?? 'all'}`}
          pageFrom={search.pageFrom}
          pageTo={search.pageTo}
          onSubmit={open}
        />
      </header>

      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="secondary"
          size="sm"
          onClick={() => shift(-(span + 1))}
          disabled={!windowed || (search.pageFrom ?? 0) === 0}
        >
          Предыдущее окно
        </Button>
        <Button variant="secondary" size="sm" onClick={() => shift(span + 1)} disabled={!windowed}>
          Следующее окно
        </Button>
        <Button variant="ghost" size="sm" onClick={() => open({ chunk: search.chunk })}>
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
                  className={`rounded-xl border bg-white px-4 py-3 shadow-sm ${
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
