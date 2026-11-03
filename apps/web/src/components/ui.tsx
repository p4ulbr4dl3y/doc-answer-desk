import { useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type {
  ButtonHTMLAttributes,
  InputHTMLAttributes,
  KeyboardEvent,
  ReactNode,
  Ref,
} from 'react'

import { useDismiss } from '@/lib/dismiss'
import { describeError } from '@/lib/errors'

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'quietDanger' | 'danger'
type ButtonSize = 'sm' | 'md'

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
  size?: ButtonSize
  ref?: Ref<HTMLButtonElement>
}

/*
 * Every hover is guarded by `enabled:`. A disabled button is still under the pointer — it
 * is disabled precisely where the reader is looking — and an unguarded `hover:bg` outranks
 * the `disabled:bg` that sits beside it, because `:hover` is one more pseudo-class. The
 * «Спросить» of an empty field turned into a pale box with no word in it that way: the
 * hover painted `bg-ink-soft` and the disabled label kept `text-ink-soft`.
 */
const VARIANTS: Record<ButtonVariant, string> = {
  /*
   * The disabled state still reads as the page's action: it loses contrast, not its
   * shape. A pale rectangle where a black button used to be reads as a broken screen.
   */
  primary:
    // Disabled keeps a legible label: a word nobody can read is not a calmer action, it is
    // a missing one. The tone drops below `ink`, not under `ink-soft`.
    'bg-ink text-sheet enabled:can-hover:bg-ink-soft active:translate-y-px disabled:bg-rule disabled:text-ink-soft disabled:active:translate-y-0',
  secondary:
    'border border-rule-strong bg-sheet text-ink enabled:can-hover:border-ink-faint enabled:can-hover:bg-paper disabled:text-ink-soft disabled:border-rule-strong disabled:bg-sheet',
  ghost:
    'text-ink-soft enabled:can-hover:bg-rule/60 enabled:can-hover:text-ink disabled:text-ink-faint',
  // A rare destructive action stays reachable without competing with reading actions.
  quietDanger: 'text-rust enabled:can-hover:bg-rust-soft disabled:text-rust/40',
  danger: 'bg-rust-fill text-on-danger enabled:can-hover:bg-rust-fill/90 disabled:bg-rust-fill/40',
}

const SIZES: Record<ButtonSize, string> = {
  // A phone needs 44px; a mouse does not, so the desktop value stays compact.
  sm: 'min-h-11 px-3 py-1.5 text-small md:min-h-8 md:px-2.5 md:py-1',
  md: 'min-h-11 px-3.5 py-2 text-body md:min-h-9',
}

/**
 * The close affordance of a floating panel. It is a square target on a phone and a
 * compact one under a mouse, so every panel closes in the same place and the same way.
 */
export function CloseButton({
  label,
  onClick,
  className = '',
}: {
  label: string
  onClick: () => void
  className?: string
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      className={`flex size-11 shrink-0 items-center justify-center rounded-control text-read leading-none text-ink-faint transition-colors can-hover:bg-rule/60 can-hover:text-ink md:size-8 ${className}`}
    >
      ×
    </button>
  )
}

export function Button({
  variant = 'primary',
  size = 'md',
  type = 'button',
  className = '',
  ref,
  ...rest
}: ButtonProps) {
  return (
    <button
      ref={ref}
      type={type}
      className={`inline-flex items-center justify-center gap-2 rounded-control font-medium transition-[background-color,border-color,color,transform] duration-150 ease-out-quick disabled:cursor-not-allowed motion-safe:active:scale-[0.97] disabled:active:scale-100 ${VARIANTS[variant]} ${SIZES[size]} ${className}`}
      {...rest}
    />
  )
}

export type SelectOption = { value: string; label: string }

/**
 * `field` is a control with its own box; `inline` is the value of a labelled line —
 * "Фрагментов в ответе 10" — where a second bordered rectangle would only repeat the
 * label above it and take a row of its own.
 */
type SelectVariant = 'field' | 'inline'

const SELECT_TRIGGER: Record<SelectVariant, string> = {
  field:
    'flex min-h-11 w-full items-center justify-between gap-3 rounded-control border border-rule-strong bg-sheet px-2.5 text-left text-small text-ink transition-colors duration-150 ease-out-quick enabled:can-hover:border-ink-faint focus-visible:border-ink disabled:cursor-not-allowed disabled:text-ink-faint md:min-h-9',
  inline:
    'flex min-h-11 items-center gap-1 rounded-control px-1.5 text-small text-ink transition-colors duration-150 ease-out-quick enabled:can-hover:bg-rule/60 focus-visible:bg-rule/60 disabled:cursor-not-allowed disabled:text-ink-faint md:min-h-8',
}

/** How much room a list needs under its control before it is worth flipping above it. */
const LIST_ROOM = 200

/** Where a popup sits, in window coordinates, so it can be drawn outside its own parent. */
type Anchor = { top: number; bottom: number; left: number; right: number }

/**
 * A select drawn by this interface, not by the operating system: the native popup cannot
 * inherit paper, ink or the marker, and on a Mac it lands in the middle of the page as a
 * dark blue menu. The keyboard and the ARIA contract are kept in full (combobox pattern),
 * because replacing the widget must not cost a keyboard user anything.
 */
export function Select({
  value,
  options,
  onChange,
  label,
  className = '',
  disabled = false,
  variant = 'field',
}: {
  value: string
  options: readonly SelectOption[]
  onChange: (value: string) => void
  /** Accessible name; the visible label sits next to the control. */
  label: string
  className?: string
  disabled?: boolean
  variant?: SelectVariant
}) {
  const id = useId()
  const root = useRef<HTMLDivElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [anchor, setAnchor] = useState<Anchor | null>(null)
  const selected = Math.max(
    0,
    options.findIndex((option) => option.value === value),
  )
  const [active, setActive] = useState(selected)
  const optionId = (index: number) => `${id}-option-${index}`

  useDismiss(open, () => setOpen(false), [root, listRef])

  // The list is drawn at the top of the document, not inside its own row: a popover that
  // caps its height with `overflow-y-auto` — the request settings do — would slice a list
  // that hangs below the control, and the reader would see half a menu and a scrollbar
  // around it. The anchor is re-measured while it is open, so the list follows the panel
  // it belongs to when that panel scrolls or the window changes.
  useEffect(() => {
    if (!open) return
    function measure() {
      const element = root.current
      if (!element) return
      const box = element.getBoundingClientRect()
      setAnchor({ top: box.top, bottom: box.bottom, left: box.left, right: box.right })
    }
    measure()
    window.addEventListener('scroll', measure, true)
    window.addEventListener('resize', measure)
    return () => {
      window.removeEventListener('scroll', measure, true)
      window.removeEventListener('resize', measure)
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    document.getElementById(`${id}-option-${active}`)?.scrollIntoView({ block: 'nearest' })
  }, [active, open, id])

  function choose(index: number) {
    const option = options[index]
    if (option) onChange(option.value)
    setOpen(false)
  }

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    if (!open) {
      if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) {
        event.preventDefault()
        setActive(selected)
        setOpen(true)
      }
      return
    }

    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive((index) => (index + step + options.length) % options.length)
      return
    }
    if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault()
      setActive(event.key === 'Home' ? 0 : options.length - 1)
      return
    }
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      choose(active)
      return
    }
    if (event.key === 'Escape' || event.key === 'Tab') {
      if (event.key === 'Escape') event.preventDefault()
      setOpen(false)
    }
  }

  return (
    <div ref={root} className={`relative ${className}`}>
      <button
        type="button"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={`${id}-list`}
        aria-activedescendant={open ? optionId(active) : undefined}
        aria-label={label}
        disabled={disabled}
        onClick={() => {
          if (open) {
            setOpen(false)
            return
          }
          setActive(selected)
          setOpen(true)
        }}
        onKeyDown={onKeyDown}
        className={SELECT_TRIGGER[variant]}
      >
        <span className="truncate">{options[selected]?.label ?? ''}</span>
        <svg
          viewBox="0 0 12 8"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
          className={`size-3 shrink-0 text-ink-faint transition-transform duration-150 ease-out-quick ${
            open ? 'rotate-180' : ''
          }`}
        >
          <path d="M1 1.5 6 6.5l5-5" />
        </svg>
      </button>

      {open && anchor
        ? createPortal(
            <div
              ref={listRef}
              role="listbox"
              id={`${id}-list`}
              aria-label={label}
              style={{
                position: 'fixed',
                minWidth: anchor.right - anchor.left,
                ...(anchor.bottom + LIST_ROOM < window.innerHeight || anchor.top < LIST_ROOM
                  ? { top: anchor.bottom + 4 }
                  : { bottom: window.innerHeight - anchor.top + 4 }),
                ...(variant === 'inline'
                  ? { right: window.innerWidth - anchor.right }
                  : { left: anchor.left }),
              }}
              className="z-40 max-h-64 w-max max-w-64 overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-1 shadow-pop"
              onMouseDown={(event) => event.preventDefault()}
            >
              {options.map((option, index) => {
                const isSelected = option.value === value
                return (
                  <div
                    key={option.value}
                    id={optionId(index)}
                    role="option"
                    aria-selected={isSelected}
                    onMouseEnter={() => setActive(index)}
                    onClick={() => choose(index)}
                    className={`flex cursor-pointer items-center justify-between gap-3 rounded-control px-2 py-1.5 text-small ${
                      index === active ? 'bg-paper' : ''
                    } ${isSelected ? 'font-medium text-ink' : 'text-ink-soft'}`}
                  >
                    <span className="truncate">{option.label}</span>
                    {isSelected ? (
                      <svg
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                        className="size-3.5 shrink-0"
                      >
                        <path d="m5 12 4.5 4.5L19 7" />
                      </svg>
                    ) : null}
                  </div>
                )
              })}
            </div>,
            document.body,
          )
        : null}
    </div>
  )
}

/**
 * A key, not a box: the frame belongs to the control the hint sits in, so a bordered keycap
 * inside a bordered button was a third hairline in a 32px object. Mono and faint is enough
 * to read as a key, and it stops shouting from the masthead.
 */
export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="font-mono text-micro leading-4 text-ink-faint">{children}</kbd>
}

/** The tick and the dash: the only two things a box can say besides "empty". */
const TICK = 'M2 6.2 4.7 9 10 3.4'

function BoxGlyph({ variant }: { variant: 'tick' | 'dash' }) {
  return (
    <svg
      viewBox="0 0 12 12"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={`pointer-events-none absolute size-3 text-sheet opacity-0 transition-opacity ${
        variant === 'tick' ? 'peer-checked:opacity-100' : 'peer-indeterminate:opacity-100'
      }`}
    >
      <path d={variant === 'tick' ? TICK : 'M2.5 6h7'} />
    </svg>
  )
}

const BOX =
  'peer size-4 shrink-0 appearance-none rounded-control border border-rule-strong bg-sheet transition-colors checked:border-ink checked:bg-ink indeterminate:border-ink indeterminate:bg-ink disabled:cursor-not-allowed disabled:border-rule disabled:bg-transparent'

type BoxProps = Omit<
  InputHTMLAttributes<HTMLInputElement>,
  'type' | 'checked' | 'onChange' | 'className'
> & { checked: boolean; onChange: (next: boolean) => void; indeterminate?: boolean }

/**
 * The box is drawn, not borrowed.
 *
 * A native checkbox paints itself in the platform's palette: Chrome draws a rounded square,
 * iOS a filled one with no border, and the browser's accent colour moves only the fill. On
 * a sheet of paper that is a control from another application - and it was two such
 * controls, since half the screens had already been drawn by hand. So the input keeps its
 * role, its focus ring and its keyboard behaviour, and loses only its appearance.
 */
export function Checkbox({ checked, onChange, indeterminate = false, ...rest }: BoxProps) {
  const ref = (node: HTMLInputElement | null) => {
    if (node) node.indeterminate = indeterminate
  }
  return (
    <span className="relative mt-0.5 flex size-4 shrink-0 items-center justify-center">
      <input
        type="checkbox"
        ref={ref}
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className={BOX}
        {...rest}
      />
      <BoxGlyph variant="tick" />
      {/* A half-picked list says so: a box that reads "off" over three ticked rows is the
          one lie a control must never tell. */}
      {indeterminate ? <BoxGlyph variant="dash" /> : null}
    </span>
  )
}

/**
 * A radio is a box with one answer. Same anatomy: the ring is ours, the behaviour is the
 * platform's - one tab stop per group, arrows move the choice.
 */
export function Radio({ checked, onChange, ...rest }: BoxProps) {
  return (
    <span className="relative mt-0.5 flex size-4 shrink-0 items-center justify-center">
      <input
        type="radio"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className={`${BOX.replace('rounded-control', 'rounded-full')} checked:border-[5px]`}
        {...rest}
      />
    </span>
  )
}

export function Spinner({ label = 'Загрузка' }: { label?: string }) {
  return (
    <span role="status" className="inline-flex items-center gap-2 text-small text-ink-faint">
      <svg
        className="size-3.5 motion-safe:animate-spin"
        viewBox="0 0 24 24"
        fill="none"
        aria-hidden="true"
      >
        <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="3" opacity="0.25" />
        <path
          d="M21 12a9 9 0 0 0-9-9"
          stroke="currentColor"
          strokeWidth="3"
          strokeLinecap="round"
        />
      </svg>
      <span>{label}</span>
    </span>
  )
}

/**
 * The shape of the list that is coming. A skeleton keeps the page from jumping when the
 * answer arrives, which a centred spinner cannot do.
 */
export function Skeleton({ rows = 3, className = '' }: { rows?: number; className?: string }) {
  return (
    <div aria-hidden="true" className={`space-y-2 ${className}`}>
      {Array.from({ length: rows }, (_, index) => (
        <div
          key={index}
          className="h-11 motion-safe:animate-pulse rounded-control bg-rule/50"
          style={{ opacity: 1 - index * 0.15 }}
        />
      ))}
    </div>
  )
}

/** The top of every screen: one title scale, one rule, actions on the right. */
export function PageHeader({
  title,
  description,
  eyebrow,
  actions,
  back,
}: {
  title: ReactNode
  description?: ReactNode
  eyebrow?: ReactNode
  actions?: ReactNode
  back?: ReactNode
}) {
  return (
    <header className="flex flex-col items-start gap-y-3 border-b border-rule pb-5 sm:flex-row sm:flex-wrap sm:items-end sm:justify-between sm:gap-x-6">
      <div className="min-w-0 space-y-1.5">
        {back ? <div className="mb-1">{back}</div> : null}
        {eyebrow ? <p className="rule-label">{eyebrow}</p> : null}
        <h1 className="font-serif text-heading tracking-[-0.01em] text-ink sm:text-display">
          {title}
        </h1>
        {description ? (
          <p className="max-w-xl text-body leading-6 text-ink-soft">{description}</p>
        ) : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  )
}

export function Card({
  title,
  subtitle,
  actions,
  children,
  className = '',
}: {
  title?: ReactNode
  subtitle?: ReactNode
  actions?: ReactNode
  children: ReactNode
  className?: string
}) {
  return (
    <section className={`rounded-panel border border-rule bg-sheet ${className}`}>
      {title || subtitle || actions ? (
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-rule px-4 py-2.5">
          <div className="min-w-0">
            {title ? (
              <h2 className="text-small font-medium tracking-tight text-ink">{title}</h2>
            ) : (
              <span />
            )}
            {subtitle ? <p className="text-caption text-ink-faint">{subtitle}</p> : null}
          </div>
          {actions}
        </header>
      ) : null}
      {children}
    </section>
  )
}

type BadgeTone = 'neutral' | 'green' | 'amber' | 'red' | 'blue'

// Squared, monospaced and bordered: a label from a filing cabinet, not a status pill.
const TONES: Record<BadgeTone, string> = {
  neutral: 'border-rule-strong text-ink-soft',
  green: 'border-jade/25 bg-jade-soft text-jade',
  amber: 'border-marker bg-marker-soft text-ink',
  red: 'border-rust/25 bg-rust-soft text-rust',
  blue: 'border-azure/20 bg-azure-soft text-azure',
}

export function Badge({ children, tone = 'neutral' }: { children: ReactNode; tone?: BadgeTone }) {
  return (
    <span
      className={`inline-flex items-center rounded-control border px-1.5 py-0.5 font-mono text-caption font-medium ${TONES[tone]}`}
    >
      {children}
    </span>
  )
}

/**
 * A block with nothing in it: one sentence and the way out.
 *
 * `title` is optional because the card that holds an empty state already has a header:
 * two headings saying "nothing here" is one too many.
 */
export function EmptyState({
  title,
  children,
  action,
}: {
  title?: string
  children?: ReactNode
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center gap-1.5 px-6 py-10 text-center">
      {title ? <p className="font-serif text-title-sm text-ink">{title}</p> : null}
      {children ? <p className="max-w-sm text-small leading-5 text-ink-soft">{children}</p> : null}
      {action ? <div className="mt-2">{action}</div> : null}
    </div>
  )
}

export function ErrorNotice({
  error,
  title = 'Не удалось загрузить',
  onRetry,
}: {
  error: unknown
  title?: string
  onRetry?: () => void
}) {
  return (
    <div
      role="alert"
      className="rounded-control border border-rust/30 bg-rust-soft px-4 py-3 text-small"
    >
      <p className="font-medium text-rust">{title}</p>
      <p className="mt-1 break-words text-ink-soft">{describeError(error)}</p>
      {onRetry ? (
        <div className="mt-3">
          <Button variant="secondary" size="sm" onClick={onRetry}>
            Повторить
          </Button>
        </div>
      ) : null}
    </div>
  )
}

export function Progress({ done, total }: { done: number; total: number | null }) {
  const percent = total && total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0
  return (
    <div className="space-y-1.5">
      <div
        className="h-1 overflow-hidden rounded-full bg-rule"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={total ?? undefined}
        aria-valuenow={total ? Math.min(done, total) : undefined}
      >
        <div
          className="h-full rounded-full bg-ink transition-[width] duration-300 ease-out-quick"
          style={{ width: `${percent}%` }}
        />
      </div>
      <p className="numeric font-mono text-caption text-ink-faint">
        {total === null ? `${done} обработано` : `${done} из ${total}`}
      </p>
    </div>
  )
}
