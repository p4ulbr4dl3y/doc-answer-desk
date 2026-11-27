import type { ReactNode } from 'react'

import { Button } from './ui'

export type ConfirmTone = 'danger' | 'primary'

/**
 * The second step of a consequential act, in one order everywhere.
 *
 * The safe choice comes first and takes focus; the act that cannot be undone sits last,
 * where the eye and the thumb arrive after reading what it will do. An irreversible act
 * says so in words: a red button alone is a colour a reader has to know, not a fact the
 * screen tells them.
 *
 * `tone="primary"` is for a confirmation that is consequential but reversible — rotating
 * a secret, re-reading a document. Everything that cannot be taken back is `danger`.
 */
export function Confirm({
  question,
  confirmLabel,
  cancelLabel = 'Отмена',
  onConfirm,
  onCancel,
  tone = 'danger',
  className = '',
}: {
  question: ReactNode
  confirmLabel: ReactNode
  cancelLabel?: string
  onConfirm: () => void
  onCancel: () => void
  tone?: ConfirmTone
  className?: string
}) {
  const irreversible = tone === 'danger'
  // Callers may already spell the warning out; the component must not say it twice.
  const questionSaysIt = typeof question === 'string' && /без возврата/i.test(question)

  return (
    <div className={`flex flex-wrap items-center gap-x-3 gap-y-2 ${className}`}>
      <p className="text-small text-ink-soft">
        {question}
        {irreversible && !questionSaysIt ? (
          <>
            {' '}
            <span className="text-caption text-ink-faint">без возврата</span>
          </>
        ) : null}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="secondary" size="sm" autoFocus onClick={onCancel}>
          {cancelLabel}
        </Button>
        <Button variant={irreversible ? 'danger' : 'primary'} size="sm" onClick={onConfirm}>
          {confirmLabel}
        </Button>
      </div>
    </div>
  )
}
