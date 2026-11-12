import { ConfirmInline } from '@/components/ConfirmInline'
import { Button } from '@/components/ui'
import { documentsLabel } from '@/lib/format'
import { BOUNDS } from '@/lib/wire'

/**
 * The bar that appears when rows are selected: what is picked on the left, what can be
 * done with it on the right, one edge per question.
 *
 * It is its own surface because it is the one part of the list that is not the list: a
 * bulk act, its two-step confirmation and the tag form that belongs to it. The list stays
 * a list, and the bar grows here when a second bulk act appears.
 */
export function SelectionBar({
  count,
  inset,
  canEdit,
  busy,
  tagsOpen,
  onTagsOpen,
  confirm,
  onConfirmDelete,
  onDelete,
  adoptable,
  onAdopt,
  onAsk,
  onClear,
  tagKey,
  tagValue,
  onTagKey,
  onTagValue,
  onAssignTag,
  assignable,
  error,
}: {
  count: number
  /** How tall the desktop masthead is, measured: the bar sticks under it, not under a guess. */
  inset: number
  canEdit: boolean
  busy: boolean
  tagsOpen: boolean
  onTagsOpen: (open: boolean) => void
  confirm: boolean
  onConfirmDelete: (open: boolean) => void
  /** Enqueue the selected documents as one job. */
  onDelete: () => void
  /**
   * How many of the selected documents have a heading nobody adopted yet. The act is offered
   * only then, and it says how many names it changes when that is not the whole selection.
   */
  adoptable: number
  /** Name those documents by the heading the OCR read in each (ADR-0091). */
  onAdopt: () => void
  onAsk: () => void
  onClear: () => void
  tagKey: string
  tagValue: string
  onTagKey: (value: string) => void
  onTagValue: (value: string) => void
  onAssignTag: () => void
  assignable: boolean
  error: string | null
}) {
  return (
    <div
      // Under the chrome that is actually there: 57px on a desktop, nothing on a phone
      // where the header is hidden, plus the notch. A constant of 64px left a band of
      // rows sliding through the gap above the bar.
      style={{ top: `calc(${inset}px + env(safe-area-inset-top))` }}
      className="sticky z-20 rounded-panel border border-rule-strong bg-sheet px-3 py-2 shadow-pop"
    >
      {/*
          What is selected on the left, what can be done with it on the right: one
          edge per question. The destructive action is the second step of a two-step
          confirm, so it can stand next to the primary without a separator between them.
        */}
      <div
        className="flex flex-wrap items-center gap-x-2 gap-y-1.5"
        onKeyDown={(event) => {
          if (event.key === 'Escape' && tagsOpen) onTagsOpen(false)
        }}
      >
        <p className="text-small font-medium text-ink">
          Выбрано: <span className="numeric">{documentsLabel(count)}</span>
        </p>
        <Button variant="ghost" size="sm" onClick={onClear} disabled={busy}>
          Снять выбор
        </Button>

        {confirm ? (
          <div className="flex w-full flex-wrap items-center gap-2 md:ml-auto md:w-auto">
            <p className="text-caption text-ink-soft">
              Удалить <span className="numeric">{count}</span> без возврата?
            </p>
            <ConfirmInline
              actionLabel="Да, удалить"
              busyLabel="Удаляю…"
              busy={busy}
              onCancel={() => onConfirmDelete(false)}
              onConfirm={onDelete}
              className="max-md:w-full"
            />
          </div>
        ) : (
          <div className="ml-auto flex flex-wrap items-center gap-2 max-md:w-full">
            {canEdit ? (
              <Button
                variant="ghost"
                size="sm"
                aria-expanded={tagsOpen}
                onClick={() => {
                  onTagsOpen(!tagsOpen)
                  // Two intents never share the bar: a delete confirm is not a place
                  // to type a tag.
                  onConfirmDelete(false)
                }}
                disabled={busy}
                // Open is the same step the rows take, not the page ground: a pressed
                // control painted with `bg-paper` digs a hole in the card in the dark theme.
                className={tagsOpen ? 'bg-rule/60 text-ink' : ''}
              >
                Теги
              </Button>
            ) : null}
            {canEdit && adoptable > 0 ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={onAdopt}
                disabled={busy}
                title="Названием станет заголовок, распознанный в самом документе"
              >
                {adoptable === count
                  ? 'Назвать по заголовку'
                  : `Назвать по заголовку (${adoptable})`}
              </Button>
            ) : null}
            {canEdit ? (
              <Button
                variant="quietDanger"
                size="sm"
                onClick={() => {
                  onConfirmDelete(true)
                  onTagsOpen(false)
                }}
                disabled={busy}
              >
                Удалить
              </Button>
            ) : null}
            <Button size="sm" onClick={onAsk} disabled={busy} className="max-md:flex-1">
              Спросить по выбранным
            </Button>
          </div>
        )}
      </div>

      {/*
          A form, not a caption: every field gets its label above it and its own line,
          and the row is as wide as its controls — nothing stretches into the empty
          half of the bar.
        */}
      {canEdit && tagsOpen ? (
        <form
          className="mt-2 flex flex-wrap items-end gap-2 border-t border-rule pt-2"
          onSubmit={(event) => {
            event.preventDefault()
            onAssignTag()
          }}
        >
          <label className="block w-full text-caption text-ink-soft md:w-40">
            Тег
            <input
              autoFocus
              value={tagKey}
              onChange={(event) => onTagKey(event.target.value)}
              placeholder="коллекция"
              maxLength={BOUNDS.maxDocumentAttrChars}
              className="field mt-1 block w-full"
            />
          </label>
          <label className="block w-full text-caption text-ink-soft md:w-40">
            Значение
            <input
              value={tagValue}
              onChange={(event) => onTagValue(event.target.value)}
              placeholder="2026"
              maxLength={BOUNDS.maxDocumentAttrChars}
              className="field mt-1 block w-full"
            />
          </label>
          <Button
            type="submit"
            variant="secondary"
            size="sm"
            disabled={!assignable}
            className="max-md:w-full"
          >
            Назначить
          </Button>
        </form>
      ) : null}

      {error ? (
        <p role="alert" className="text-caption text-rust">
          {error}
        </p>
      ) : null}
    </div>
  )
}
