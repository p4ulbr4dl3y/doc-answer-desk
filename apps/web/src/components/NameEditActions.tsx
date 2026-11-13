import { IconButton } from './ui'

/**
 * The end of an inline rename, shared by a document, a dialogue and a key. It finishes a
 * field; it is not the confirmation of a destructive act. Those keep their written words.
 * The caller owns the form and its validation; this pair owns only the same two controls.
 */
export function NameEditActions({
  onCancel,
  busy = false,
  canSave = true,
}: {
  onCancel: () => void
  busy?: boolean
  canSave?: boolean
}) {
  return (
    <div className="flex shrink-0 items-center gap-1">
      <IconButton
        type="submit"
        variant="primary"
        icon="check"
        label="Сохранить"
        busy={busy}
        disabled={!canSave}
      />
      <IconButton icon="close" label="Отмена" onClick={onCancel} disabled={busy} />
      {busy ? (
        <span role="status" className="sr-only">
          Сохраняю…
        </span>
      ) : null}
    </div>
  )
}
