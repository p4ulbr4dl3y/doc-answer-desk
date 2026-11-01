import { useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { useDeleteSession, useRenameSession } from '@/api/queries'
import { formatDate } from '@/lib/format'

import { Button, ErrorNotice } from './ui'

/**
 * The dialogue's name, and the two things a reader may do to it.
 *
 * Renaming happens in place: a name is a small edit, not a page. Deleting asks once, in
 * the same corner, so a misclick never destroys a dialogue; the caller moves the reader
 * away afterwards. Both live behind one quiet trigger: they are housekeeping, not part
 * of reading the answer.
 */
export function SessionHeader({
  sessionId,
  title,
  startedAt,
  canWrite,
  onDeleted,
  actions,
}: {
  sessionId: string
  title: string
  startedAt?: string | null
  /** A read-only token still opens the dialogue; it just cannot rename or remove it. */
  canWrite: boolean
  onDeleted: () => void
  /** The screen's own action, usually "Новый диалог". */
  actions?: ReactNode
}) {
  const rename = useRenameSession(sessionId)
  const remove = useDeleteSession(sessionId)
  const [draft, setDraft] = useState<string | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [menu, setMenu] = useState(false)
  const menuButtonRef = useRef<HTMLButtonElement>(null)

  const value = draft ?? title
  const blank = value.trim().length === 0

  async function save() {
    const next = value.trim()
    if (!next || next === title) {
      setDraft(null)
      return
    }
    try {
      await rename.mutateAsync(next)
      setDraft(null)
    } catch {
      // Shown below; the draft stays so the name can be fixed and saved again.
    }
  }

  async function destroy() {
    try {
      await remove.mutateAsync()
      onDeleted()
    } catch {
      // A 403 or a network failure is an error, not a silent success.
    }
  }

  return (
    <header className="min-w-0 space-y-1.5">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        {draft === null ? (
          <h1
            className="line-clamp-2 min-w-0 flex-1 font-serif text-title tracking-[-0.01em] text-ink"
            title={title}
          >
            {title}
          </h1>
        ) : (
          <form
            className="flex min-w-0 flex-1 flex-wrap items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              if (!blank && !rename.isPending) void save()
            }}
          >
            <input
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              aria-label="Название диалога"
              maxLength={80}
              autoFocus
              className="field min-w-0 flex-1"
            />
            <Button type="submit" size="sm" disabled={blank || rename.isPending}>
              {rename.isPending ? 'Сохраняю…' : 'Сохранить'}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setDraft(null)
                rename.reset()
              }}
            >
              Отмена
            </Button>
          </form>
        )}
      </div>

      {/* The date and the housekeeping trigger sit under the name, so the name keeps the
          full width and never truncates while there is room to read it. */}
      {draft === null ? (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          {startedAt ? (
            <p className="numeric mr-auto font-mono text-caption text-ink-faint">
              {formatDate(startedAt)}
            </p>
          ) : (
            <span className="mr-auto" />
          )}

          {actions ? (
            <div className="hidden shrink-0 items-center gap-2 md:flex">{actions}</div>
          ) : null}

          {confirming ? (
            <div className="flex flex-wrap items-center gap-1">
              <span className="text-caption text-ink-soft">Удалить диалог?</span>
              <Button
                variant="danger"
                size="sm"
                onClick={() => void destroy()}
                disabled={remove.isPending}
              >
                {remove.isPending ? 'Удаляю…' : 'Удалить'}
              </Button>
              <Button variant="ghost" size="sm" onClick={() => setConfirming(false)}>
                Отмена
              </Button>
            </div>
          ) : canWrite ? (
            <div className="relative">
              <button
                type="button"
                ref={menuButtonRef}
                aria-haspopup="menu"
                aria-expanded={menu}
                aria-label="Действия с диалогом"
                onClick={() => setMenu((open) => !open)}
                className="inline-flex size-11 items-center justify-center rounded-control text-ink-faint transition-colors hover:bg-rule/60 hover:text-ink md:size-8"
              >
                <svg viewBox="0 0 24 24" fill="currentColor" className="size-4" aria-hidden="true">
                  <circle cx="5" cy="12" r="1.5" />
                  <circle cx="12" cy="12" r="1.5" />
                  <circle cx="19" cy="12" r="1.5" />
                </svg>
              </button>
              {menu ? (
                <>
                  <div
                    aria-hidden="true"
                    className="fixed inset-0 z-10"
                    onClick={() => setMenu(false)}
                  />
                  <div
                    role="menu"
                    aria-label="Действия с диалогом"
                    className="absolute right-0 top-full z-20 mt-1 w-44 rounded-panel border border-rule-strong bg-sheet p-1 shadow-pop"
                    onKeyDown={(event) => {
                      if (event.key === 'Escape') {
                        setMenu(false)
                        menuButtonRef.current?.focus()
                      }
                    }}
                  >
                    <button
                      type="button"
                      role="menuitem"
                      autoFocus
                      onClick={() => {
                        setMenu(false)
                        setDraft(title)
                      }}
                      className="flex min-h-11 w-full items-center rounded-control px-2.5 py-2 text-left text-small text-ink transition-colors hover:bg-paper focus:bg-paper focus:outline-none md:min-h-0"
                    >
                      Переименовать
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMenu(false)
                        setConfirming(true)
                      }}
                      className="flex min-h-11 w-full items-center rounded-control px-2.5 py-2 text-left text-small text-rust transition-colors hover:bg-rust-soft focus:bg-rust-soft focus:outline-none md:min-h-0"
                    >
                      Удалить
                    </button>
                  </div>
                </>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}

      {rename.isError ? <ErrorNotice error={rename.error} title="Название не сохранилось" /> : null}
      {remove.isError ? <ErrorNotice error={remove.error} title="Диалог не удалился" /> : null}
    </header>
  )
}
