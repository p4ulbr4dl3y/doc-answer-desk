import { useMemo, useState } from 'react'

import type { CorrectionPage, Page, PageLayoutBody } from '@/api/types'
import {
  BLOCK_TYPES,
  BLOCK_TYPE_WORD,
  isDirty,
  moveBlock,
  removeBlock,
  setText,
  setType,
  toDraft,
  toLayoutBody,
  type PageDraft,
} from '@/lib/corrections'
import { ApiError } from '@/lib/errors'

import { Button, Select } from './ui'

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
  onSave,
  onCancel,
  onRestore,
  restoring = false,
}: {
  page: Page
  /** The server's row for this page: its revision is what the save must echo back. */
  doubt: CorrectionPage | undefined
  saving: boolean
  /** Writes the page and says which revision it became, so a second save is not a conflict. */
  onSave: (body: PageLayoutBody) => Promise<CorrectionResult>
  onCancel: () => void
  /** Ask the server to forget the human page; only offered when there is one. */
  onRestore?: () => void
  restoring?: boolean
}) {
  const revision = doubt?.revision ?? 0
  const [draft, setDraft] = useState<PageDraft>(() => toDraft(page, revision))
  const [conflict, setConflict] = useState(false)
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

  async function save() {
    setConflict(false)
    const result = await onSave(toLayoutBody(draft))
    if (!result.saved) {
      if (result.error instanceof ApiError && result.error.code === 'LayoutConflict') {
        setConflict(true)
      }
      return
    }
    // The draft becomes the revision the server just wrote: the page on screen and the
    // revision a second save echoes back are the same page, not one behind each other.
    setDraft((current) => ({ ...current, revision: result.revision }))
    setSaved(result.revision)
  }

  return (
    <div data-page-editor className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 border-b border-rule pb-2">
        <p className="rule-label">
          Правка · <span className="numeric">{draft.blocks.length}</span> блоков
        </p>
        <p className="text-caption text-ink-faint">
          {/* The page's own line steps aside while it is open, so the reason it was worth a
              look travels here instead of stacking a second row of capitals above this one. */}
          {doubt && doubt.words ? `${doubt.words} · ` : ''}
          {revision === 0 ? 'машинная разметка' : `ревизия ${revision}`}
        </p>
      </div>

      <ol className="space-y-2">
        {draft.blocks.map((block, position) => (
          <li
            key={block.id}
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
                disabled={position === 0}
                onClick={() => setDraft((current) => moveBlock(current, block.id, position - 1))}
              >
                ↑
              </Button>
              <Button
                variant="ghost"
                size="sm"
                aria-label={`Опустить блок ${position + 1}`}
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
              className="field field-sizing-content max-h-[45dvh] min-h-16 resize-y leading-relaxed"
            />
          </li>
        ))}
      </ol>

      {draft.blocks.length === 0 ? (
        <p className="text-caption text-ink-faint">
          На странице не осталось блоков: это честный способ убрать мусор, но текст страницы
          исчезнет из поиска после переиндексации.
        </p>
      ) : null}

      <p className="max-w-measure text-caption text-ink-faint">
        Поиск увидит правку после переиндексации страницы: страница и цитаты — сразу, чанки — на
        следующем ингесте.
      </p>

      {conflict ? (
        <p className="max-w-measure space-y-1" data-layout-conflict>
          <span className="rule-label block">Не сохранено</span>
          <span className="block text-caption text-ink">
            Страницу уже поправили — этот вариант не отправлен, чтобы не затереть чужой. Закройте
            правку и откройте страницу заново.
          </span>
        </p>
      ) : null}

      {saved !== null && !dirty ? (
        <p className="text-caption text-ink-faint" data-layout-saved>
          Сохранено · ревизия <span className="numeric">{saved}</span>
        </p>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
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
        {revision > 0 && onRestore ? (
          <Button
            variant="ghost"
            onClick={onRestore}
            disabled={restoring}
            data-layout-restore
            // Away from the primary: undoing a person's page is not the neighbour of «Сохранить».
            className="ml-auto"
          >
            Вернуть машинную разметку
          </Button>
        ) : null}
      </div>
    </div>
  )
}
