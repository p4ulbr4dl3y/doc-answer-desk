import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { can, useChunkSearch, useMe } from '@/api/queries'
import type { SearchHit } from '@/api/types'
import { RequestSettings } from '@/components/RequestSettings'
import {
  Button,
  Card,
  CloseButton,
  EmptyState,
  ErrorNotice,
  PageHeader,
  Skeleton,
} from '@/components/ui'
import { documentsLabel, fileName, pageLabel, plural } from '@/lib/format'
import type { SearchSearch } from '@/lib/search'
import { DEFAULT_SEARCH_K } from '@/lib/search'
import { usePageTitle } from '@/lib/title'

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
  const [settingsOpen, setSettingsOpen] = useState(false)
  const settingsRef = useRef<HTMLDivElement>(null)
  const settingsButtonRef = useRef<HTMLButtonElement>(null)

  const q = params.q ?? ''
  const k = params.k ?? DEFAULT_SEARCH_K
  const allowed = can(me.data, 'search')
  const results = useChunkSearch({ ...params, q, k }, allowed)
  usePageTitle(q ? `Поиск: ${q}` : 'Поиск')

  useEffect(() => {
    if (!settingsOpen) return
    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node
      if (settingsRef.current?.contains(target) || settingsButtonRef.current?.contains(target)) {
        return
      }
      setSettingsOpen(false)
    }
    function onKeyDown(event: globalThis.KeyboardEvent) {
      // An open Select owns Escape first; only then does the panel close.
      if (event.key !== 'Escape' || event.defaultPrevented) return
      setSettingsOpen(false)
      settingsButtonRef.current?.focus()
    }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [settingsOpen])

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
          <Button
            ref={settingsButtonRef}
            variant="ghost"
            size="sm"
            aria-expanded={settingsOpen}
            onClick={() => setSettingsOpen((open) => !open)}
          >
            Настройки
            <svg
              viewBox="0 0 12 8"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              className={`size-3 transition-transform duration-150 ease-out-quick ${
                settingsOpen ? 'rotate-180' : ''
              }`}
            >
              <path d="M1 1.5 6 6.5l5-5" />
            </svg>
          </Button>
        </form>

        {settingsOpen ? (
          <div
            ref={settingsRef}
            className="mt-2 max-h-[70dvh] overflow-y-auto rounded-panel border border-rule bg-sheet p-3 md:absolute md:right-0 md:top-full md:z-20 md:w-72 md:border-rule-strong md:shadow-pop"
          >
            <div className="mb-2 flex items-center justify-between gap-2 border-b border-rule pb-1.5">
              <p className="text-small font-medium text-ink">Настройки</p>
              <CloseButton
                label="Закрыть настройки"
                onClick={() => {
                  setSettingsOpen(false)
                  settingsButtonRef.current?.focus()
                }}
              />
            </div>
            <RequestSettings
              value={{ k: params.k, max_per_document: params.max_per_document }}
              hasDocuments={false}
              showStrict={false}
              onChange={(patch) => update({ k: patch.k, max_per_document: patch.max_per_document })}
            />
          </div>
        ) : null}
      </div>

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
