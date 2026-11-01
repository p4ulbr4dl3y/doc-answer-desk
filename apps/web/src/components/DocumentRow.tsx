import { Link } from '@tanstack/react-router'
import { useState } from 'react'

import type { DocumentInfo } from '@/api/types'
import { Button } from '@/components/ui'
import { hasTag, readerTags, tagLabel } from '@/lib/corpus'
import type { Tag } from '@/lib/corpus'
import { documentName, fileName, pagesLabel } from '@/lib/format'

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

  const tags = readerTags(document.attrs)
  const file = fileName(document.source_name || document.source)
  // A one-page document has no page range to choose from: the number is the whole document.
  const pages =
    document.page_to > document.page_from ? pagesLabel(document.page_from, document.page_to) : ''
  const meta = [file && file !== name ? file : '', pages].filter(Boolean).join(' · ')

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
    <li className="group flex items-start gap-3 px-4 py-3.5 transition-colors duration-150 ease-out-quick hover:bg-paper/60">
      {/* A 16px box is the glyph, not the target: the label around it is 44x44. */}
      <label className="flex size-11 shrink-0 items-start justify-center pt-1">
        <input
          type="checkbox"
          className="size-5 accent-ink"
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
                className="field min-h-11 bg-sheet px-2 md:min-h-9"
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
              className="block min-w-0 truncate text-body font-medium tracking-[-0.005em] text-ink underline-offset-4 hover:underline hover:decoration-marker hover:decoration-2 max-md:-my-3 max-md:py-3"
              title={name}
            >
              {name}
            </Link>
          </div>
        )}

        {meta ? (
          <p className="numeric mt-0.5 break-words font-mono text-caption text-ink-faint">{meta}</p>
        ) : null}

        {tags.length > 0 ? (
          <ul className="mt-1 flex flex-wrap gap-1.5">
            {tags.map((tag) => {
              const active = hasTag(activeTags, tag)
              return (
                <li key={`${tag.key}=${tag.value}`}>
                  <button
                    type="button"
                    aria-pressed={active}
                    onClick={() => onFilterTag(tag)}
                    className={`inline-flex min-h-11 items-center rounded-control border px-2 font-mono text-caption transition-colors duration-150 ease-out-quick md:min-h-7 ${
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
          <p role="alert" className="mt-1 text-caption text-rust">
            Название не сохранилось. Попробуйте ещё раз.
          </p>
        ) : null}
      </div>

      {canRename && !editing ? (
        <button
          type="button"
          onClick={startEditing}
          aria-label={`Переименовать «${name}»`}
          title="Переименовать"
          className="flex size-11 shrink-0 items-center justify-center rounded-control text-ink-faint transition-opacity duration-150 ease-out-quick hover:bg-paper hover:text-ink focus-visible:opacity-100 md:size-8 md:opacity-50 md:group-hover:opacity-100 md:group-focus-within:opacity-100"
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            className="size-4"
          >
            <path d="M4 20h4L18.5 9.5a2.1 2.1 0 0 0-3-3L5 17v3Z" />
            <path d="m14.5 5.5 4 4" />
          </svg>
        </button>
      ) : null}
    </li>
  )
}
