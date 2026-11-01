import type { ButtonHTMLAttributes, ReactNode } from 'react'

import { describeError } from '@/lib/errors'

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'quietDanger' | 'danger'
type ButtonSize = 'sm' | 'md'

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
  size?: ButtonSize
}

const VARIANTS: Record<ButtonVariant, string> = {
  primary:
    'bg-ink text-sheet hover:bg-ink-soft active:translate-y-px disabled:bg-rule disabled:text-ink-faint disabled:active:translate-y-0',
  secondary:
    'border border-rule-strong bg-sheet text-ink hover:border-ink-faint hover:bg-paper disabled:text-ink-faint disabled:hover:border-rule-strong disabled:hover:bg-sheet',
  ghost: 'text-ink-soft hover:bg-rule/50 hover:text-ink disabled:text-ink-faint',
  // A rare destructive action stays reachable without competing with reading actions.
  quietDanger: 'text-rust hover:bg-rust-soft disabled:text-rust/40',
  danger: 'bg-rust text-white hover:bg-rust/90 disabled:bg-rust/40',
}

const SIZES: Record<ButtonSize, string> = {
  // A phone needs 44px; a mouse does not, so the desktop value stays compact.
  sm: 'min-h-11 px-3 py-1.5 text-[13px] md:min-h-8 md:px-2.5 md:py-1',
  md: 'min-h-11 px-3.5 py-2 text-sm',
}

export function Button({
  variant = 'primary',
  size = 'md',
  type = 'button',
  className = '',
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      className={`inline-flex items-center justify-center gap-2 rounded-control font-medium transition-[background-color,border-color,color,transform] duration-150 ease-out-quick disabled:cursor-not-allowed ${VARIANTS[variant]} ${SIZES[size]} ${className}`}
      {...rest}
    />
  )
}

export function Spinner({ label = 'Загрузка' }: { label?: string }) {
  return (
    <span role="status" className="inline-flex items-center gap-2 text-sm text-ink-faint">
      <svg className="size-3.5 animate-spin" viewBox="0 0 24 24" fill="none" aria-hidden="true">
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

export function Card({
  title,
  actions,
  children,
  className = '',
}: {
  title?: ReactNode
  actions?: ReactNode
  children: ReactNode
  className?: string
}) {
  return (
    <section className={`rounded-panel border border-rule bg-sheet ${className}`}>
      {(title || actions) && (
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-rule px-4 py-2.5">
          {title ? (
            <h2 className="text-[13px] font-semibold tracking-tight text-ink">{title}</h2>
          ) : (
            <span />
          )}
          {actions}
        </header>
      )}
      {children}
    </section>
  )
}

type BadgeTone = 'neutral' | 'green' | 'amber' | 'red' | 'blue'

// Squared, monospaced and bordered: a label from a filing cabinet, not a status pill.
const TONES: Record<BadgeTone, string> = {
  neutral: 'border-rule text-ink-soft',
  green: 'border-jade/25 bg-jade-soft text-jade',
  amber: 'border-marker bg-marker-soft text-ink',
  red: 'border-rust/25 bg-rust-soft text-rust',
  blue: 'border-azure/20 bg-azure-soft text-azure',
}

export function Badge({ children, tone = 'neutral' }: { children: ReactNode; tone?: BadgeTone }) {
  return (
    <span
      className={`inline-flex items-center rounded-[3px] border px-1.5 py-0.5 font-mono text-[11px] font-medium ${TONES[tone]}`}
    >
      {children}
    </span>
  )
}

export function EmptyState({
  title,
  children,
  action,
}: {
  title: string
  children?: ReactNode
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center gap-1.5 px-6 py-10 text-center">
      <p className="font-serif text-[17px] text-ink">{title}</p>
      {children ? <p className="max-w-sm text-[13px] text-ink-soft">{children}</p> : null}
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
      className="rounded-control border border-rust/30 bg-rust-soft px-4 py-3 text-sm"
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
      <div className="h-1 overflow-hidden rounded-full bg-rule">
        <div
          className="h-full rounded-full bg-ink transition-[width] duration-300 ease-out-quick"
          style={{ width: `${percent}%` }}
        />
      </div>
      <p className="numeric font-mono text-[11px] text-ink-faint">
        {total === null ? `${done} обработано` : `${done} из ${total}`}
      </p>
    </div>
  )
}
