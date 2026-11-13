import { ConfirmInline } from '@/components/ConfirmInline'
import { Button } from '@/components/ui'
import { documentsLabel } from '@/lib/format'

/**
 * The bar that appears when rows are selected: what is picked on the left, what can be
 * done with it on the right, one edge per question.
 *
 * It is its own surface because it is the one part of the list that is not the list: a
 * bulk act and its two-step confirmation. The list stays a list.
 */
export function SelectionBar({
  count,
  inset,
  canEdit,
  busy,
  confirm,
  onConfirmDelete,
  onDelete,
  onAsk,
  onClear,
  error,
}: {
  count: number
  /** How tall the desktop masthead is, measured: the bar sticks under it, not under a guess. */
  inset: number
  canEdit: boolean
  busy: boolean
  confirm: boolean
  onConfirmDelete: (open: boolean) => void
  /** Enqueue the selected documents as one job. */
  onDelete: () => void
  onAsk: () => void
  onClear: () => void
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
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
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
                variant="quietDanger"
                size="sm"
                onClick={() => {
                  onConfirmDelete(true)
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

      {error ? (
        <p role="alert" className="text-caption text-rust">
          {error}
        </p>
      ) : null}
    </div>
  )
}
