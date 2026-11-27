import type { InputHTMLAttributes, ReactNode } from 'react'

export { ErrorNotice } from './ErrorNotice'
import { buttonClass, HOVER_STEP, type ButtonProps } from './button'
import { Icon, type IconName } from './icons'

/**
 * The close affordance of a floating panel. It is a square target on a phone and a
 * compact one under a mouse, so every panel closes in the same place and the same way.
 */
export function CloseButton({
  label,
  onClick,
  className = '',
  disabled = false,
  title,
  size = 'md',
}: {
  label: string
  onClick: () => void
  className?: string
  disabled?: boolean
  title?: string
  size?: 'sm' | 'md'
}) {
  const sizeClass = size === 'sm' ? 'size-7 md:size-6' : 'size-11 md:size-8'
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={title}
      disabled={disabled}
      className={`flex shrink-0 items-center justify-center rounded-control text-read leading-none text-ink-faint transition-colors can-hover:${HOVER_STEP} can-hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink disabled:opacity-40 ${sizeClass} ${className}`}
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
    <button ref={ref} type={type} className={buttonClass({ variant, size, className })} {...rest} />
  )
}

/** One box for icon-only actions. The glyph is 16px; the touch target stays 44px. */
export function IconButton({
  icon,
  label,
  title,
  pressed,
  busy = false,
  variant = 'ghost',
  size = 'sm',
  disabled,
  className = '',
  ...rest
}: Omit<ButtonProps, 'children' | 'aria-label'> & {
  icon: IconName
  label: string
  pressed?: boolean
  busy?: boolean
}) {
  return (
    <Button
      {...rest}
      variant={variant}
      size={size}
      disabled={disabled || busy}
      aria-label={label}
      aria-pressed={pressed}
      aria-busy={busy || undefined}
      title={title ?? label}
      className={`shrink-0 px-0 ${size === 'md' ? 'w-11 md:w-9' : 'w-11 md:w-8'} ${className}`}
    >
      <Icon
        name={busy ? 'loading' : icon}
        className={busy ? 'size-4 motion-safe:animate-spin' : 'size-4'}
      />
    </Button>
  )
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

// A radio is a ring: the border shows the answer and the sheet stays visible in the middle.
// The selected border is the only 2px line in the system; a hairline ring is invisible.
const RADIO = `${BOX.replace('rounded-control', 'rounded-full')} checked:border-2 checked:border-ink checked:bg-sheet` // design-allow: R8 R9 ADR-0064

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
        className={RADIO}
        {...rest}
      />
    </span>
  )
}

export function Spinner({ label = 'Загружаю…' }: { label?: string }) {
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
    <div className={className}>
      {/* A caption next to the bars: rows alone read as a rendering glitch, and a lone
          spinner elsewhere on the screen does not say what is being waited for. */}
      <p className="mb-2 text-small text-ink-faint">Загружаю…</p>
      <div aria-hidden="true" className="space-y-2">
        {Array.from({ length: rows }, (_, index) => (
          <div
            key={index}
            className="h-11 motion-safe:animate-pulse rounded-control bg-rule/50"
            style={{ opacity: 1 - index * 0.15 }}
          />
        ))}
      </div>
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
  // A screen title is set optically, not metrically: the serif face needs the tighter
  // tracking to hold a heading together at this size.
  const titleClass = 'font-serif text-heading tracking-[-0.01em] text-ink' // design-allow: R3 ADR-0038

  return (
    <header className="flex flex-col items-start gap-y-3 border-b border-rule pb-5 sm:flex-row sm:flex-wrap sm:items-end sm:justify-between sm:gap-x-6">
      <div className="min-w-0 space-y-1.5">
        {back ? <div className="mb-1">{back}</div> : null}
        {eyebrow ? <p className="rule-label">{eyebrow}</p> : null}
        <h1 className={titleClass}>{title}</h1>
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
  leading,
  children,
  className = '',
  label,
}: {
  title?: ReactNode
  subtitle?: ReactNode
  actions?: ReactNode
  /** A control that belongs to the whole section, before its name: select-all, an icon. */
  leading?: ReactNode
  children: ReactNode
  className?: string
  /** The section's name when it has no visible heading. */
  label?: string
}) {
  return (
    <section
      aria-label={label}
      className={`rounded-panel border border-rule bg-sheet ${className}`}
    >
      {title || subtitle || actions || leading ? (
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-rule px-4 py-2.5">
          {leading}
          {title || subtitle ? (
            <div className="min-w-0 flex-1">
              {title ? (
                <h2
                  title={typeof title === 'string' ? title : undefined}
                  className="truncate font-serif text-title-sm text-ink"
                >
                  {title}
                </h2>
              ) : null}
              {subtitle ? <p className="text-caption text-ink-faint">{subtitle}</p> : null}
            </div>
          ) : null}
          {actions}
        </header>
      ) : null}
      {children}
    </section>
  )
}

type BadgeTone = 'neutral' | 'green' | 'red' | 'blue'

// Squared, monospaced and bordered: a label from a filing cabinet, not a status pill.
// Attention is information (`blue`) or an error (`red`); the marker is only "here now".
const TONES: Record<BadgeTone, string> = {
  neutral: 'border-rule-strong text-ink-soft',
  green: 'border-jade/25 bg-jade-soft text-jade',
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
/**
 * `titleAs="h1"` is for the verdict that *is* the screen — a route that was not found, a
 * section the reader may not enter. Everywhere else the title sits under a page header and
 * is a paragraph; the screen already has one name and this is a note inside it.
 */
export function EmptyState({
  title,
  titleAs = 'p',
  align = 'center',
  children,
  action,
}: {
  title?: string
  titleAs?: 'p' | 'h1'
  /**
   * `start` belongs to the emptiness that answers a control on the same screen: under a
   * search field the verdict stands on the field's axis, or the screen reads as two layouts
   * pasted together. An emptiness that *is* the screen keeps the centre.
   */
  align?: 'center' | 'start'
  children?: ReactNode
  action?: ReactNode
}) {
  const Title = titleAs
  const centred = align === 'center'
  return (
    <div
      // No side padding when the verdict shares an axis: `px-6` indented it 24px past the
      // field it answers, which is the misalignment it was mean to fix.
      className={`flex flex-col gap-1.5 py-10 ${
        centred ? 'items-center px-6 text-center' : 'items-start text-start'
      }`}
    >
      {title ? <Title className="font-serif text-title-sm text-ink">{title}</Title> : null}
      {children ? <p className="max-w-sm text-small leading-5 text-ink-soft">{children}</p> : null}
      {action ? <div className="mt-2">{action}</div> : null}
    </div>
  )
}

export function Progress({ done, total }: { done: number; total: number | null }) {
  const percent = total && total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0
  return (
    <div className="space-y-1.5">
      <div
        className="h-1 overflow-hidden rounded-full bg-rule" // design-allow: R8 ADR-0038
        role="progressbar"
        aria-label="Ход обработки"
        aria-valuemin={0}
        aria-valuemax={total ?? undefined}
        aria-valuenow={total ? Math.min(done, total) : undefined}
      >
        <div
          className="h-full rounded-full bg-ink transition-[width] duration-300 ease-out-quick" // design-allow: R8 ADR-0038
          style={{ width: `${percent}%` }}
        />
      </div>
      <p className="numeric font-mono text-caption text-ink-faint">
        {total === null ? `${done} обработано` : `${done} из ${total}`}
      </p>
    </div>
  )
}
