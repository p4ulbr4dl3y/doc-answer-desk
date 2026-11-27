import type { ReactNode } from 'react'

import { Button } from './ui'

/**
 * The second step of a destructive act, in one order everywhere.
 *
 * The safe choice comes first and takes focus; the act that cannot be undone sits last,
 * where the eye and the thumb arrive after reading what it will do. A confirmation that
 * changes its order between screens asks the reader to re-learn it on the one click where
 * a mistake costs something.
 */
export function ConfirmInline({
  cancelLabel = 'Отмена',
  actionLabel,
  busyLabel,
  busy = false,
  variant = 'danger',
  onCancel,
  onConfirm,
  className = '',
}: {
  cancelLabel?: string
  actionLabel: ReactNode
  /** What the act says while it runs; the label otherwise. */
  busyLabel?: ReactNode
  busy?: boolean
  variant?: 'danger' | 'primary'
  onCancel: () => void
  onConfirm: () => void
  className?: string
}) {
  return (
    <div className={`flex flex-wrap items-center gap-2 ${className}`}>
      <Button variant="secondary" size="sm" autoFocus onClick={onCancel} disabled={busy}>
        {cancelLabel}
      </Button>
      <Button variant={variant} size="sm" onClick={onConfirm} disabled={busy}>
        {busy && busyLabel ? busyLabel : actionLabel}
      </Button>
    </div>
  )
}
