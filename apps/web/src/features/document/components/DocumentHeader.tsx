import { Link } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'

import { ConfirmInline } from '@/components/ConfirmInline'
import { Button, Checkbox } from '@/components/ui'
import { scrollBehavior } from '@/lib/scroll'
import { BOUNDS } from '@/lib/wire'

import type { useDocumentActions } from '../hooks/useDocumentActions'

/** What the head can do to the whole document; the hook owns the state. */
type DocumentActions = ReturnType<typeof useDocumentActions>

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
  correctedCount,
  actions,
}: {
  title: string
  source: string
  subtitle: string
  fromFile: boolean
  /** Pages a person already corrected: the re-read question quotes the count. */
  correctedCount: number
  /** The rename, the re-read and the delete, with their own state (`useDocumentActions`). */
  actions: DocumentActions
}) {
  const {
    renaming,
    draft,
    setDraft: onDraft,
    saveTitle: onSaveTitle,
    setRenaming,
    confirmReread,
    setConfirmReread,
    readDocumentAgain: onReread,
    thoroughOffered,
    thorough,
    setThorough,
    rereadingDocument: rereadPending,
    renamingPending,
    rereadQueued,
    confirmDelete,
    setConfirmDelete,
    deleteDocument: onDelete,
    deleting: deletePending,
  } = actions
  const onCancelRename = () => setRenaming(false)
  const onCancelReread = () => setConfirmReread(false)
  const onCancelDelete = () => setConfirmDelete(false)
  const rereadRef = useRef<HTMLDivElement>(null)
  const deleteRef = useRef<HTMLDivElement>(null)

  // The confirmation is drawn in the head, but the button that asks for it sits in the
  // sticky toolbar forty pages down. A reader who pressed «Удалить» there must not have to
  // guess whether anything happened: bring the question to the nearest edge and put the
  // safe answer under the focus, as the inline confirmations elsewhere do.
  useEffect(() => {
    const node = confirmReread ? rereadRef.current : confirmDelete ? deleteRef.current : null
    node?.scrollIntoView({ block: 'nearest', behavior: scrollBehavior() })
  }, [confirmReread, confirmDelete])

  // The name of the document, not an interface label: the optical tracking is part of the
  // serif setting, and a file name takes the mono it is actually stored in.
  const titleClass = `${fromFile ? 'font-mono text-read break-all' : 'font-serif text-heading'} line-clamp-3 break-words tracking-[-0.01em] text-ink` // design-allow: R3 ADR-0038

  return (
    <header className="relative space-y-3 border-b border-rule pb-4">
      <div className="min-w-0">
        <h1 className={titleClass} title={source && source !== title ? source : title}>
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
              maxLength={BOUNDS.maxDocumentTitleChars}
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
        <div
          ref={rereadRef}
          className="flex flex-wrap items-baseline gap-x-2 gap-y-1"
          data-confirm-reread
        >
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
          {/* The one place the reader chooses how hard the engine looks (ADR-0094): at the
              moment they already know the first reading was not good enough. Off unless
              asked for — the cost is in the label, because it is the reason to hesitate. */}
          {thoroughOffered ? (
            <label className="flex min-h-11 basis-full cursor-pointer items-start gap-2 md:min-h-0">
              <Checkbox checked={thorough} onChange={setThorough} disabled={rereadPending} />
              <span className="max-w-measure text-small text-ink-soft">
                Точной моделью — каждая страница читается заметно дольше
              </span>
            </label>
          ) : null}
          <ConfirmInline
            cancelLabel="Оставить"
            actionLabel={thoroughOffered && thorough ? 'Прочитать точно' : 'Распознать заново'}
            busyLabel="Ставлю в очередь…"
            busy={rereadPending}
            variant="primary"
            onCancel={onCancelReread}
            onConfirm={onReread}
          />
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
        <div ref={deleteRef} className="flex flex-wrap items-center gap-2">
          <span className="text-small text-ink-soft">Удалить «{title}» без возврата?</span>
          <ConfirmInline
            actionLabel="Удалить"
            busyLabel="Удаляю…"
            busy={deletePending}
            onCancel={onCancelDelete}
            onConfirm={onDelete}
          />
        </div>
      ) : null}
    </header>
  )
}
