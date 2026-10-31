import type { ButtonHTMLAttributes, ReactNode } from 'react'

import { ApiError, describeError } from '@/lib/errors'

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger'
type ButtonSize = 'sm' | 'md'

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
  size?: ButtonSize
}

const VARIANTS: Record<ButtonVariant, string> = {
  primary:
    'bg-neutral-900 text-white hover:bg-neutral-700 disabled:bg-neutral-400 disabled:hover:bg-neutral-400',
  secondary:
    'border border-neutral-300 bg-white text-neutral-900 hover:bg-neutral-100 disabled:text-neutral-400',
  ghost: 'text-neutral-700 hover:bg-neutral-200 disabled:text-neutral-400',
  danger: 'bg-red-700 text-white hover:bg-red-600 disabled:bg-red-300',
}

const SIZES: Record<ButtonSize, string> = {
  // A phone needs 44px; a mouse does not, so the desktop value stays compact.
  sm: 'min-h-11 px-3 py-1.5 text-xs md:min-h-8 md:px-2.5 md:py-1',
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
      className={`inline-flex items-center justify-center gap-2 rounded-md font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-neutral-900 disabled:cursor-not-allowed ${VARIANTS[variant]} ${SIZES[size]} ${className}`}
      {...rest}
    />
  )
}

export function Spinner({ label = 'Загрузка' }: { label?: string }) {
  return (
    <span role="status" className="inline-flex items-center gap-2 text-sm text-neutral-500">
      <svg className="size-4 animate-spin" viewBox="0 0 24 24" fill="none" aria-hidden="true">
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
    <section className={`rounded-xl border border-neutral-200 bg-white shadow-sm ${className}`}>
      {(title || actions) && (
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-neutral-200 px-4 py-3">
          {title ? <h2 className="text-sm font-semibold text-neutral-900">{title}</h2> : <span />}
          {actions}
        </header>
      )}
      {children}
    </section>
  )
}

type BadgeTone = 'neutral' | 'green' | 'amber' | 'red' | 'blue'

const TONES: Record<BadgeTone, string> = {
  neutral: 'bg-neutral-100 text-neutral-700',
  green: 'bg-emerald-100 text-emerald-800',
  amber: 'bg-amber-100 text-amber-900',
  red: 'bg-red-100 text-red-800',
  blue: 'bg-sky-100 text-sky-900',
}

export function Badge({ children, tone = 'neutral' }: { children: ReactNode; tone?: BadgeTone }) {
  return (
    <span
      className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${TONES[tone]}`}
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
    <div className="flex flex-col items-center gap-2 px-6 py-10 text-center">
      <p className="text-sm font-medium text-neutral-900">{title}</p>
      {children ? <p className="max-w-md text-sm text-neutral-500">{children}</p> : null}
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
  const apiError = error instanceof ApiError ? error : null
  const fields = apiError ? Object.entries(apiError.fields) : []
  return (
    <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm">
      <p className="font-medium text-red-900">{title}</p>
      <p className="mt-1 break-words text-red-800">{describeError(error)}</p>
      {fields.length > 0 ? (
        <dl className="mt-2 space-y-1">
          {fields.map(([name, message]) => (
            <div key={name} className="flex gap-2 text-xs text-red-800">
              <dt className="font-mono">{name}</dt>
              <dd>{message}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {apiError?.requestId ? (
        <p className="mt-2 font-mono text-xs text-red-700">request: {apiError.requestId}</p>
      ) : null}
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
    <div className="space-y-1">
      <div className="h-2 overflow-hidden rounded-full bg-neutral-200">
        <div
          className="h-full rounded-full bg-neutral-900 transition-all"
          style={{ width: `${percent}%` }}
        />
      </div>
      <p className="text-xs text-neutral-500">
        {total === null ? `${done} обработано` : `${done} из ${total}`}
      </p>
    </div>
  )
}
