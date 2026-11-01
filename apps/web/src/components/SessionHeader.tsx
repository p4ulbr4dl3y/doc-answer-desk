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
    <header className="min-w-0 space-y-1.5">
      {draft === null ? (
        <h1 className="truncate font-serif text-[21px] leading-7 text-ink">{title}</h1>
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
            className="min-h-11 min-w-0 flex-1 rounded-control border border-rule-strong bg-sheet px-2 py-1 text-[16px] text-ink outline-none focus:border-ink md:min-h-8"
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

      {/* Provenance and the two edits sit on one line under the name, so the name keeps
          the full width and never truncates while there is room to read it. */}
      {draft === null ? (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
          {startedAt ? (
            <p className="numeric mr-auto font-mono text-[11px] text-ink-faint">
              {formatDate(startedAt)}
            </p>
          ) : (
            <span className="mr-auto" />
          )}
          {canWrite ? (
            <div className="flex flex-wrap items-center gap-1">
              {confirming ? (
                <>
                  <span className="text-[12px] text-ink-soft">Удалить диалог?</span>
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
      ) : null}

      {rename.isError ? <ErrorNotice error={rename.error} title="Название не сохранилось" /> : null}
      {remove.isError ? <ErrorNotice error={remove.error} title="Диалог не удалился" /> : null}
    </header>
  )
}
