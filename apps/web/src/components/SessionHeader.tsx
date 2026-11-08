import { useState } from 'react'

import { useDeleteSession, useRenameSession } from '@/api/queries'
import { formatDate } from '@/lib/format'
import { BOUNDS } from '@/lib/wire'

import { ActionsMenu } from './ActionsMenu'
import { ConfirmInline } from './ConfirmInline'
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
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        {draft === null ? (
          <h1
            className="line-clamp-3 min-w-0 flex-1 text-balance font-serif text-title tracking-[-0.01em] text-ink md:line-clamp-2" // design-allow: R3 ADR-0038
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
              maxLength={BOUNDS.sessionTitleChars}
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

          {confirming ? (
            <div className="flex flex-wrap items-center gap-1">
              <span className="text-caption text-ink-soft">Удалить диалог без возврата?</span>
              <ConfirmInline
                actionLabel="Удалить"
                busyLabel="Удаляю…"
                busy={remove.isPending}
                onCancel={() => setConfirming(false)}
                onConfirm={() => void destroy()}
              />
            </div>
          ) : canWrite ? (
            <ActionsMenu
              label="Действия с диалогом"
              items={[
                { label: 'Переименовать', onSelect: () => setDraft(title) },
                { label: 'Удалить', danger: true, onSelect: () => setConfirming(true) },
              ]}
            />
          ) : null}
        </div>
      ) : null}

      {rename.isError ? <ErrorNotice error={rename.error} title="Название не сохранилось" /> : null}
      {remove.isError ? <ErrorNotice error={remove.error} title="Диалог не удалился" /> : null}
    </header>
  )
}
