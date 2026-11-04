import { Link } from '@tanstack/react-router'

import { Button } from '@/components/ui'

/**
 * The head of a document: its name, and the three questions about the whole document.
 *
 * The file name is not a subtitle: the reader is already inside the document, and
 * `ecology__mnr-gov-ru__2026-04-006189c2.pdf` under the heading says nothing they can use.
 * It stays reachable through the title's own tooltip and the actions, where it is a copy,
 * not a caption.
 */
export function DocumentHeader({
  title,
  source,
  subtitle,
  fromFile,
  renaming,
  draft,
  onDraft,
  onSaveTitle,
  onCancelRename,
  renamingPending,
  confirmReread,
  correctedCount,
  onReread,
  rereadPending,
  onCancelReread,
  rereadQueued,
  confirmDelete,
  onDelete,
  deletePending,
  onCancelDelete,
}: {
  title: string
  source: string
  subtitle: string
  fromFile: boolean
  renaming: boolean
  draft: string
  onDraft: (value: string) => void
  onSaveTitle: () => void
  onCancelRename: () => void
  renamingPending: boolean
  confirmReread: boolean
  correctedCount: number
  onReread: () => void
  rereadPending: boolean
  onCancelReread: () => void
  rereadQueued: boolean
  confirmDelete: boolean
  onDelete: () => void
  deletePending: boolean
  onCancelDelete: () => void
}) {
  return (
    <header className="relative space-y-3 border-b border-rule pb-4">
      <div className="min-w-0">
        <h1
          className={`break-words tracking-[-0.01em] text-ink ${
            fromFile ? 'font-mono text-read break-all' : 'font-serif text-heading sm:text-display'
          }`}
          title={source && source !== title ? source : undefined}
        >
          {title}
        </h1>
        {subtitle ? (
          <p className="numeric mt-1 truncate text-caption text-ink-faint" title={subtitle}>
            {subtitle}
          </p>
        ) : null}
      </div>

      {renaming ? (
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            onSaveTitle()
          }}
        >
          <label className="min-w-0 flex-1 basis-56">
            <span className="sr-only">Новое название документа</span>
            <input
              autoFocus
              value={draft}
              maxLength={300}
              onChange={(event) => onDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Escape') onCancelRename()
              }}
              className="field"
            />
          </label>
          <Button type="submit" size="sm" disabled={renamingPending || !draft.trim()}>
            {renamingPending ? 'Сохраняю…' : 'Сохранить'}
          </Button>
          <Button variant="ghost" size="sm" onClick={onCancelRename} disabled={renamingPending}>
            Отмена
          </Button>
        </form>
      ) : null}

      {confirmReread ? (
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1" data-confirm-reread>
          {/* The count is the reason the answer is not simply «да»: the pages a person
              corrected are exactly the ones a re-read must not touch. When there are none,
              the screen has nothing to warn about and says only what it is about to do. */}
          <span className="max-w-measure text-small text-ink-soft">
            Прочитать заново все страницы?
            {correctedCount > 0 ? (
              <>
                {' '}
                Исправлено человеком: <span className="numeric">{correctedCount}</span> — останется
                как есть.
              </>
            ) : null}
          </span>
          <Button variant="secondary" size="sm" onClick={onReread} disabled={rereadPending}>
            {rereadPending ? 'Ставлю в очередь…' : 'Распознать заново'}
          </Button>
          <Button variant="ghost" size="sm" onClick={onCancelReread}>
            Оставить
          </Button>
        </div>
      ) : null}

      {rereadQueued ? (
        <p className="text-caption text-ink-faint" data-reread-queued>
          {/* A job was queued, not finished: the line says what happened, so it stays true
              for as long as it is on screen. The word that names the place is the link —
              a second "очередь" at the end of the sentence would be the same fact twice. */}
          Документ в{' '}
          <Link to="/queue" className="underline decoration-rule-strong underline-offset-4">
            очереди
          </Link>{' '}
          на перечитывание.
        </p>
      ) : null}

      {confirmDelete ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-small text-ink-soft">Удалить «{title}»?</span>
          <Button variant="danger" size="sm" onClick={onDelete} disabled={deletePending}>
            {deletePending ? 'Удаляю…' : 'Удалить'}
          </Button>
          <Button variant="ghost" size="sm" onClick={onCancelDelete}>
            Отмена
          </Button>
        </div>
      ) : null}
    </header>
  )
}
