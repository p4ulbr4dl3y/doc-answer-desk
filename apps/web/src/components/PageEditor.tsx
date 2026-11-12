import { useCallback, useEffect, useMemo, useState } from 'react'

import type { CorrectionPage, Page, PageLayoutBody } from '@/api/types'
import {
  BLOCK_TYPES,
  BLOCK_TYPE_WORD,
  addBlock,
  isDirty,
  moveBlock,
  removeBlock,
  setText,
  setType,
  toDraft,
  toLayoutBody,
  type DraftBlock,
  type PageDraft,
} from '@/lib/corrections'
import { ApiError, describeError } from '@/lib/errors'
import { plural } from '@/lib/format'
import { scrollBehavior } from '@/lib/scroll'

import { ConfirmInline } from './ConfirmInline'
import { Select } from './select'
import { Button } from './ui'

/** What the server answered: the new revision, or the reason the write was refused. */
export type CorrectionResult = { saved: true; revision: number } | { saved: false; error: unknown }

/**
 * A page as a person reads it, with the reading made editable in place (ADR-0044).
 *
 * No geometry: a page is corrected by fixing the words and the order, not by dragging boxes.
 * The audit found 230 pages without a column cut and exactly one that a y-sort really
 * interleaves, so «move this line up» is the whole command — a canvas would be a large tool
 * for a small defect, and it would hide the text, which is the thing being corrected.
 *
 * Saving is one `PUT` of the whole page with the revision it was opened at. A stale revision
 * is a 409 that says so in words instead of overwriting a colleague's page: two people
 * correcting the same page is exactly where the last silent write loses work.
 */
export function PageEditor({
  page,
  doubt,
  saving,
  targetBlockId,
  onSave,
  onCancel,
  onRestore,
  onReload,
  onReread,
  onDirtyChange,
  onRegisterSave,
  hideBottomActions = false,
  restoring = false,
  rereading = false,
  rereadLabel = 'Распознать заново',
  seed,
}: {
  page: Page
  /** The server's row for this page: its revision is what the save must echo back. */
  doubt: CorrectionPage | undefined
  saving: boolean
  /** Focus and scroll directly to this block on opening. */
  targetBlockId?: string | null
  /** Writes the page and says which revision it became, so a second save is not a conflict. */
  onSave: (body: PageLayoutBody) => Promise<CorrectionResult>
  onCancel: () => void
  /** Ask the server to forget the human page; only offered when there is one. */
  onRestore?: () => Promise<void> | void
  /** Fetch the page and its revision again — the only way out of a stale revision. */
  onReload?: () => void
  /**
   * Hand the page back to the OCR engine (ADR-0044).
   *
   * Only offered while the page is the machine's own reading: a page a person corrected is
   * refused by the server, and the way through it is «Вернуть машинную разметку» above.
   */
  onReread?: () => Promise<void> | void
  /** Inform the parent toolbar whether edits exist. */
  onDirtyChange?: (dirty: boolean) => void
  /** Register the save method with the parent toolbar. */
  onRegisterSave?: (fn: (() => Promise<void>) | null) => void
  /** Hide the bottom action buttons when placed in a sticky toolbar. */
  hideBottomActions?: boolean
  restoring?: boolean
  rereading?: boolean
  rereadLabel?: string
  /** Lines read from a region of the scan, appended to the page on the way in. */
  seed?: readonly DraftBlock[]
}) {
  const revision = doubt?.revision ?? 0
  const [draft, setDraft] = useState<PageDraft>(() => {
    const machine = toDraft(page, revision)
    if (!seed || seed.length === 0) return machine
    // A region was read because the page was missing those lines; putting them at the end
    // is the one position that cannot be wrong for a person who is about to place them.
    return { ...machine, blocks: [...machine.blocks, ...seed] }
  })
  const [conflict, setConflict] = useState(false)
  // The headline is the outcome, and a re-read that failed wrote nothing: saying «Не сохранено»
  // over a page nobody asked to save sends the reader looking for a save that never happened.
  const [failure, setFailure] = useState<{ label: string; text: string } | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [saved, setSaved] = useState<number | null>(null)
  const dirty = useMemo(() => isDirty(draft, page), [draft, page])

  const typeOptions = useMemo(() => {
    const word = (type: string) => BLOCK_TYPE_WORD[type] ?? type
    const known = BLOCK_TYPES.map((type) => ({ value: type, label: word(type) }))
    // A page may carry a type this build has never heard of; dropping it from the list
    // would silently rewrite the block the moment a neighbour is edited.
    const extra = [...new Set(draft.blocks.map((block) => block.type))].filter(
      (type) => !(BLOCK_TYPES as readonly string[]).includes(type),
    )
    return [...known, ...extra.map((type) => ({ value: type, label: word(type) }))]
  }, [draft.blocks])

  const save = useCallback(async () => {
    setConflict(false)
    setFailure(null)
    const result = await onSave(toLayoutBody(draft))
    if (!result.saved) {
      if (result.error instanceof ApiError && result.error.code === 'LayoutConflict') {
        setConflict(true)
        return
      }
      // A refused or failed save that says nothing is a button that does not work: the
      // reader gets the same sentence the rest of the app uses for this kind of failure.
      setFailure({ label: 'Не сохранено', text: describeError(result.error) })
      return
    }
    // The draft becomes the revision the server just wrote: the page on screen and the
    // revision a second save echoes back are the same page, not one behind each other.
    setDraft((current) => ({ ...current, revision: result.revision }))
    setSaved(result.revision)
  }, [draft, onSave])

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
        event.preventDefault()
        if (dirty && !saving && !conflict) void save()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [dirty, saving, conflict, save])

  useEffect(() => {
    onRegisterSave?.(save)
    return () => onRegisterSave?.(null)
  }, [save, onRegisterSave])

  useEffect(() => {
    onDirtyChange?.(dirty)
    return () => onDirtyChange?.(false)
  }, [dirty, onDirtyChange])

  useEffect(() => {
    if (!targetBlockId) return
    const el = document.getElementById(`edit-block-${targetBlockId}`)
    if (el) {
      el.scrollIntoView({ block: 'center', behavior: scrollBehavior() })
      const textarea = el.querySelector('textarea')
      textarea?.focus()
    }
  }, [targetBlockId])

  return (
    <div data-page-editor className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 border-b border-rule pb-2">
        {/* The page's own line steps aside while the editor is open (its «СТР. 1» and rule),
            so this head takes its place instead of stacking a second row of capitals under
            it. That is why the page's number travels here: the reader is still on page 1,
            and a head that dropped the number would make the page anonymous while it is
            being rewritten. Facts about the page on the left, the page's state on the right. */}
        <p className="rule-label">
          Стр. <span className="numeric">{page.index + 1}</span> · Правка
          {doubt?.words ? <span className="text-ink-faint"> · {doubt.words}</span> : null}
        </p>
        <p className="text-caption text-ink-faint">
          <span className="numeric">{draft.blocks.length}</span>{' '}
          {plural(draft.blocks.length, 'блок', 'блока', 'блоков')} ·{' '}
          {revision === 0 ? 'машинная разметка' : `ревизия ${revision}`}
        </p>
      </div>

      <ol className="space-y-2">
        {draft.blocks.map((block, position) => (
          <li
            key={block.id}
            id={`edit-block-${block.id}`}
            data-block-id={block.id}
            className="space-y-1.5 border-l border-rule pl-3"
          >
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="numeric w-6 shrink-0 text-caption text-ink-faint">
                {position + 1}
              </span>
              <Select
                value={block.type}
                options={typeOptions}
                onChange={(type) => setDraft((current) => setType(current, block.id, type))}
                label={`Тип блока ${position + 1}`}
                // Wide enough for the longest word a type can have — «номер страницы» —
                // so a select never clips the name it was added to make readable.
                className="w-32 md:w-40"
              />
              <Button
                variant="ghost"
                size="sm"
                aria-label={`Поднять блок ${position + 1}`}
                title={position === 0 ? 'Первый блок на странице' : 'Выше'}
                disabled={position === 0}
                onClick={() => setDraft((current) => moveBlock(current, block.id, position - 1))}
              >
                ↑
              </Button>
              <Button
                variant="ghost"
                size="sm"
                aria-label={`Опустить блок ${position + 1}`}
                title={position === draft.blocks.length - 1 ? 'Последний блок на странице' : 'Ниже'}
                disabled={position === draft.blocks.length - 1}
                onClick={() => setDraft((current) => moveBlock(current, block.id, position + 1))}
              >
                ↓
              </Button>
              <Button
                variant="ghost"
                size="sm"
                aria-label={`Удалить блок ${position + 1}`}
                onClick={() => setDraft((current) => removeBlock(current, block.id))}
              >
                ×
              </Button>
            </div>
            {/* A block is edited as it is read: a textarea that clips the tail hides the
                mistake the person came here to fix. `field-sizing` grows it to the text;
                the cap keeps a long block from pushing the page down by a screen. */}
            <textarea
              value={block.text}
              rows={2}
              aria-label={`Текст блока ${position + 1}`}
              onChange={(event) =>
                setDraft((current) => setText(current, block.id, event.target.value))
              }
              className="field field-sizing-content max-h-[45dvh] min-h-16 resize-y font-serif" // design-allow: R7 ADR-0064
            />
          </li>
        ))}
      </ol>

      {draft.blocks.length === 0 ? (
        <div className="space-y-2">
          <p className="max-w-measure text-caption text-ink-faint">
            На странице не осталось блоков. Пустую страницу сервер не сохранит: текст страницы исчез
            бы из документа целиком. Добавьте блок или закройте правку.
          </p>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setDraft((current) => addBlock(current, crypto.randomUUID(), ''))}
            data-layout-add
          >
            Добавить блок
          </Button>
        </div>
      ) : null}

      {conflict ? (
        <div
          className="max-w-measure space-y-2 rounded-control border border-rust/30 bg-rust-soft p-3 text-small"
          data-layout-conflict
          role="alert"
        >
          <p className="font-medium text-rust">Не сохранено</p>
          <p className="text-caption text-ink-soft">
            Страницу уже поправили — этот вариант не отправлен, чтобы не затереть чужой. Перечитав
            страницу, вы увидите её нынешний вид; написанное здесь будет потеряно.
          </p>
          {onReload ? (
            <Button variant="secondary" size="sm" onClick={onReload} data-layout-reload>
              Перечитать страницу
            </Button>
          ) : null}
        </div>
      ) : null}

      {failure ? (
        <div
          className="max-w-measure rounded-control border border-rust/30 bg-rust-soft p-3 text-small"
          data-layout-failure
          role="alert"
        >
          <p className="font-medium text-rust">{failure.label}</p>
          <p className="mt-1 text-caption text-ink-soft">{failure.text}</p>
        </div>
      ) : null}

      {saved !== null && !dirty ? (
        <p className="text-caption text-ink-faint" data-layout-saved role="status">
          Сохранено · ревизия <span className="numeric">{saved}</span>
        </p>
      ) : null}

      {hideBottomActions ? null : (
        <div className="sticky bottom-2 z-10 flex flex-wrap items-center gap-2 rounded-panel border border-rule-strong bg-sheet p-2 shadow-sheet md:p-2.5">
          <Button
            onClick={() => void save()}
            // A stale page stays stale until it is reopened: a retry would fail the same way.
            disabled={!dirty || saving || conflict}
            data-layout-save
          >
            {saving ? 'Сохраняю…' : 'Сохранить'}
          </Button>
          <Button variant="ghost" onClick={onCancel} disabled={saving} data-layout-cancel>
            {dirty ? 'Отменить правку' : 'Закрыть'}
          </Button>
          {revision > 0 && onRestore && !confirming ? (
            <Button
              variant="ghost"
              onClick={() => setConfirming(true)}
              disabled={restoring}
              data-layout-restore
              // Away from the primary: undoing a person's page is not the neighbour of «Сохранить».
              className="ml-auto"
            >
              Вернуть машинную разметку
            </Button>
          ) : null}
          {/* A mangled page is repaired by reading it again, and the engine is the only one who
              can: a draft with unsaved edits would be lost, so the offer waits for the draft to
              be saved or dropped. */}
          {revision === 0 && onReread && !dirty && !confirming ? (
            <Button
              variant="ghost"
              onClick={async () => {
                setFailure(null)
                try {
                  await onReread()
                  onCancel()
                } catch (error) {
                  setFailure({ label: 'Не прочитано', text: describeError(error) })
                }
              }}
              disabled={rereading}
              data-layout-reread
              className="ml-auto"
            >
              {rereading ? 'Читаю…' : rereadLabel}
            </Button>
          ) : null}
          {confirming ? (
            // Two taps for an irreversible thing, in place: no dialog, no undo stack — the
            // sentence says what is lost, and the second button is the one that does it.
            <div
              className="ml-auto flex flex-wrap items-baseline gap-x-2 gap-y-1"
              data-layout-restore-confirm
            >
              <span className="text-caption text-ink">Правка страницы исчезнет.</span>
              <ConfirmInline
                cancelLabel="Оставить"
                actionLabel="Вернуть"
                busyLabel="Возвращаю…"
                busy={restoring}
                onCancel={() => setConfirming(false)}
                onConfirm={async () => {
                  setFailure(null)
                  try {
                    await onRestore?.()
                    setConfirming(false)
                    onCancel()
                  } catch (error) {
                    setConfirming(false)
                    setFailure({ label: 'Не сохранено', text: describeError(error) })
                  }
                }}
              />
            </div>
          ) : null}
        </div>
      )}
    </div>
  )
}
