import { Link } from '@tanstack/react-router'
import { useState } from 'react'

import type { DocumentInfo } from '@/api/types'
import { Badge, Button } from '@/components/ui'
import { hasTag, originLabel, tagLabel } from '@/lib/corpus'
import type { Tag } from '@/lib/corpus'
import { chunksLabel, documentName, fileName, pagesLabel } from '@/lib/format'

type Props = {
  document: DocumentInfo
  selected: boolean
  onSelect: (documentId: string, selected: boolean) => void
  onRename: (documentId: string, title: string) => Promise<void>
  onFilterTag: (tag: Tag) => void
  activeTags: readonly Tag[]
  canRename: boolean
}

/**
 * One document in the corpus table: pick it, read its name, narrow by its tag.
 *
 * A rename happens in place, not in a dialog: the name is one line, and a modal for one
 * line hides the row it belongs to. `Esc` cancels, and a failed save restores the old name
 * instead of leaving a name on screen that the server never accepted.
 */
export function DocumentRow({
  document,
  selected,
  onSelect,
  onRename,
  onFilterTag,
  activeTags,
  canRename,
}: Props) {
  const name = documentName(document)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(name)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)

  const tags = Object.entries(document.attrs ?? {}).map(([key, value]) => ({ key, value }))
  const file = fileName(document.source_name || document.source)
  const meta = [file && file !== name ? file : '', pagesLabel(document.page_from, document.page_to)]
    .filter(Boolean)
    .join(' · ')

  function startEditing() {
    setDraft(name)
    setFailed(false)
    setEditing(true)
  }

  function cancelEditing() {
    setDraft(name)
    setEditing(false)
    setFailed(false)
  }

  async function save() {
    const title = draft.trim()
    if (!title || busy) return
    if (title === name) {
      setEditing(false)
      return
    }
    setBusy(true)
    setFailed(false)
    try {
      await onRename(document.document_id, title)
      setEditing(false)
    } catch {
      // The server kept the old name; show that instead of a name nobody stored.
      setDraft(name)
      setEditing(false)
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }

  return (
    <li className="flex items-start gap-3 px-4 py-3">
      <label className="flex min-h-11 items-start pt-0.5">
        <input
          type="checkbox"
          className="size-4 accent-ink"
          checked={selected}
          onChange={(event) => onSelect(document.document_id, event.target.checked)}
        />
        <span className="sr-only">Выбрать «{name}»</span>
      </label>

      <div className="min-w-0 flex-1">
        {editing ? (
          <form
            className="flex flex-wrap items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              void save()
            }}
          >
            <label className="min-w-0 flex-1 basis-48">
              <span className="sr-only">Новое название</span>
              <input
                autoFocus
                value={draft}
                maxLength={300}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') cancelEditing()
                }}
                className="min-h-11 w-full rounded-control border border-rule-strong bg-sheet px-2 text-[16px] text-ink outline-none focus:border-ink md:min-h-9 md:text-[14px]"
              />
            </label>
            <Button type="submit" size="sm" disabled={busy || !draft.trim()}>
              {busy ? 'Сохраняю…' : 'Сохранить'}
            </Button>
            <Button variant="ghost" size="sm" onClick={cancelEditing} disabled={busy}>
              Отмена
            </Button>
          </form>
        ) : (
          <div className="flex flex-wrap items-baseline gap-x-2">
            <Link
              to="/corpus/$documentId"
              params={{ documentId: document.document_id }}
              className="block min-w-0 truncate text-[14px] font-medium text-ink underline-offset-4 hover:underline hover:decoration-marker hover:decoration-2"
              title={name}
            >
              {name}
            </Link>
            {canRename ? (
              <button
                type="button"
                onClick={startEditing}
                className="rounded-[2px] px-1 text-[12px] text-ink-faint underline-offset-2 hover:text-ink hover:underline"
              >
                Переименовать
              </button>
            ) : null}
          </div>
        )}

        <p className="numeric mt-0.5 break-words font-mono text-[12px] text-ink-faint">
          {meta}
          {` · ${chunksLabel(document.chunks)}`}
        </p>

        {tags.length > 0 ? (
          <ul className="mt-1.5 flex flex-wrap gap-1">
            {tags.map((tag) => {
              const active = hasTag(activeTags, tag)
              return (
                <li key={`${tag.key}=${tag.value}`}>
                  <button
                    type="button"
                    aria-pressed={active}
                    onClick={() => onFilterTag(tag)}
                    className={`rounded-[3px] border px-1.5 py-0.5 font-mono text-[11px] transition-colors duration-150 ease-out-quick ${
                      active
                        ? 'border-ink bg-ink text-sheet'
                        : 'border-rule bg-paper text-ink-soft hover:border-ink-faint hover:text-ink'
                    }`}
                  >
                    {tagLabel(tag)}
                  </button>
                </li>
              )
            })}
          </ul>
        ) : null}

        {failed ? (
          <p role="alert" className="mt-1 text-[12px] text-rust">
            Название не сохранилось. Попробуйте ещё раз.
          </p>
        ) : null}
      </div>

      {!document.origin ? null : (
        <span className="hidden shrink-0 sm:inline">
          <Badge>{originLabel(document.origin)}</Badge>
        </span>
      )}
    </li>
  )
}
