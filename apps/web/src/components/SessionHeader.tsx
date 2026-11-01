import { useState } from 'react'

import { useDeleteSession, useRenameSession } from '@/api/queries'
import { formatDate } from '@/lib/format'

import { Button, ErrorNotice } from './ui'

/**
 * The dialogue's name, and the two things a reader may do to it.
 *
 * Renaming happens in place: a name is a small edit, not a page. Deleting asks once, in
 * the same corner, so a misclick never destroys a dialogue; the caller moves the reader
 * away afterwards.
 */
export function SessionHeader({
  sessionId,
  title,
  startedAt,
  canWrite,
  onDeleted,
}: {
  sessionId: string
  title: string
  startedAt?: string | null
  /** A read-only token still opens the dialogue; it just cannot rename or remove it. */
  canWrite: boolean
  onDeleted: () => void
}) {
  const rename = useRenameSession(sessionId)
  const remove = useDeleteSession(sessionId)
  const [draft, setDraft] = useState<string | null>(null)
  const [confirming, setConfirming] = useState(false)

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
    <header className="min-w-0 space-y-2">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          {draft === null ? (
            <h1 className="truncate text-lg font-semibold">{title}</h1>
          ) : (
            <form
              className="flex flex-wrap items-center gap-2"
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
                className="min-h-11 min-w-0 flex-1 rounded-md border border-neutral-300 px-2 py-1 text-sm outline-none focus:border-neutral-900 md:min-h-8"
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
          {startedAt && draft === null ? (
            <p className="mt-1 text-xs text-neutral-500">{formatDate(startedAt)}</p>
          ) : null}
        </div>

        {canWrite && draft === null ? (
          <div className="flex shrink-0 flex-wrap items-center gap-1">
            {confirming ? (
              <>
                <span className="text-xs text-neutral-600">Удалить диалог?</span>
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
              </>
            ) : (
              <>
                <Button variant="ghost" size="sm" onClick={() => setDraft(title)}>
                  Переименовать
                </Button>
                <Button variant="quietDanger" size="sm" onClick={() => setConfirming(true)}>
                  Удалить
                </Button>
              </>
            )}
          </div>
        ) : null}
      </div>

      {rename.isError ? <ErrorNotice error={rename.error} title="Название не сохранилось" /> : null}
      {remove.isError ? <ErrorNotice error={remove.error} title="Диалог не удалился" /> : null}
    </header>
  )
}
