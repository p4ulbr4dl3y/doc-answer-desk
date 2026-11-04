import type { InputHTMLAttributes, ReactNode, Ref } from 'react'

import { CloseButton } from './ui'

/**
 * The chrome of a surface that floats over the page.
 *
 * Three of them exist — the quick switcher, the document picker, the file list of a folder
 * — and a reader cannot tell which one they are in from the frame, which is the point: one
 * head, one field, one foot, so a fourth cannot arrive with its own manners. The body is
 * each surface's own business.
 */
export function PanelHead({
  title,
  hint,
  closeLabel,
  onClose,
}: {
  title: ReactNode
  /** What the panel holds or has chosen, beside the name: a count, a shortcut. */
  hint?: ReactNode
  closeLabel: string
  onClose: () => void
}) {
  return (
    <div className="flex items-center justify-between gap-2 px-4 pt-2.5">
      <p className="flex min-w-0 items-center gap-2 text-small font-medium text-ink">
        <span className="truncate" title={typeof title === 'string' ? title : undefined}>
          {title}
        </span>
        {hint ? (
          <span className="numeric shrink-0 text-caption font-normal text-ink-faint">{hint}</span>
        ) : null}
      </p>
      <CloseButton label={closeLabel} onClick={onClose} />
    </div>
  )
}

/**
 * A field, not a headline: the border and the icon say "type here", and the band it sits
 * in draws the rule that separates the query from what the query found.
 */
export function SearchField({
  label,
  placeholder,
  value,
  onChange,
  inputRef,
  ...aria
}: {
  label: string
  placeholder: string
  value: string
  onChange: (value: string) => void
  inputRef?: Ref<HTMLInputElement>
} & Omit<InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'className' | 'ref'>) {
  return (
    <label className="block border-b border-rule px-4 py-2.5">
      <span className="sr-only">{label}</span>
      <span className="flex items-center gap-2 rounded-control border border-rule-strong bg-sheet px-3 transition-colors can-hover:border-ink-faint focus-within:border-ink">
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          aria-hidden="true"
          className="size-4 shrink-0 text-ink-faint"
        >
          <circle cx="10.5" cy="10.5" r="6" />
          <path d="m15 15 4.5 4.5" strokeLinecap="round" />
        </svg>
        <input
          ref={inputRef}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder={placeholder}
          aria-label={label}
          className="min-h-11 w-full border-0 bg-transparent text-read text-ink outline-none placeholder:text-ink-faint md:min-h-9 md:text-body" // design-allow: R6 ADR-0038
          {...aria}
        />
      </span>
    </label>
  )
}

/** The keys this surface answers to, in the same muted voice on every panel. */
export function PanelHints({ children }: { children: ReactNode }) {
  return (
    <p className="flex flex-wrap items-center gap-1 border-t border-rule px-4 py-2 text-caption text-ink-faint">
      {children}
    </p>
  )
}

export { Kbd } from './Kbd'
